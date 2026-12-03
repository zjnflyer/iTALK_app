"""Acoustic DSP & ffmpeg audio processing engine (Ground Truth for Stage 1).

Capabilities:
- Transcode any browser audio (WebM/Opus, MP4/AAC, OGG, WAV) -> 16kHz 16-bit Mono WAV
- Adaptive-noise-floor VAD: speech segments, silence segments (>= 300ms), first-speech latency,
  effective speech duration, valid inter-sentence pause ratio (0.5s~1.5s)
- Pitch F0 estimation via normalized autocorrelation on voiced frames (80Hz~400Hz)
- RMS energy coefficient of variation (rms_cv)
- Silence-valley snapping (+-350ms) and real audio clip slicing via ffmpeg
"""

from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 20
HOP_MS = 10


def _find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    # Common winget fallback path on Windows
    fallback = Path.home() / "AppData/Local/Microsoft/WinGet/Packages"
    if fallback.exists():
        for exe in fallback.rglob("ffmpeg.exe"):
            return str(exe)
    raise RuntimeError("未检测到 ffmpeg，请确认系统 PATH 中已安装 ffmpeg。")


def convert_to_wav16k(input_path: Path, output_wav_path: Path) -> Path:
    """Transcode any audio file to 16kHz, 16-bit, mono PCM WAV."""
    ffmpeg = _find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-sample_fmt",
        "s16",
        str(output_wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode != 0 or not output_wav_path.exists():
        raise RuntimeError(f"音频转码失败: {proc.stderr.strip()[:300]}")
    return output_wav_path


def load_wav_mono(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
        channels = wf.getnchannels()
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, sr


def analyze_acoustics(wav_path: Path) -> dict[str, Any]:
    """Run full frame-level VAD, Pitch F0, and RMS dynamics analysis."""
    samples, sr = load_wav_mono(wav_path)
    duration_ms = int(round(len(samples) / sr * 1000))
    if duration_ms < 200 or len(samples) < int(sr * 0.2):
        return {
            "duration_ms": duration_ms,
            "effective_speech_ms": 0,
            "first_speech_latency_ms": duration_ms,
            "speech_segments": [],
            "silence_segments": [[0, duration_ms]],
            "valid_pause_count": 0,
            "valid_pause_ratio": 0.0,
            "f0_median_hz": 0.0,
            "f0_iqr_hz": 0.0,
            "f0_first_15s_ratio": 1.0,
            "pitch_variation_level": "unknown",
            "rms_cv": 0.0,
        }

    frame_len = int(sr * FRAME_MS / 1000)
    hop_len = int(sr * HOP_MS / 1000)
    n_frames = max(1, 1 + (len(samples) - frame_len) // hop_len)

    rms = np.zeros(n_frames, dtype=np.float32)
    zcr = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = samples[i * hop_len : i * hop_len + frame_len]
        rms[i] = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        zcr[i] = float(np.mean(seg[:-1] * seg[1:] < 0))

    # Adaptive noise floor based on 15th percentile RMS
    noise_floor = float(np.percentile(rms, 15))
    peak_rms = float(np.percentile(rms, 95))
    thresh = max(0.012, noise_floor * 2.4, peak_rms * 0.14)
    # Guard when whole signal is quiet/normalized
    if peak_rms < 0.02:
        thresh = max(0.004, peak_rms * 0.35)

    active = rms > thresh
    # Smooth tiny gaps (< 140ms) inside active speech
    max_gap_frames = 14
    smoothed = active.copy()
    i = 0
    while i < n_frames:
        if not smoothed[i]:
            j = i
            while j < n_frames and not smoothed[j]:
                j += 1
            if i > 0 and j < n_frames and (j - i) <= max_gap_frames:
                smoothed[i:j] = True
            i = j
        else:
            i += 1

    # Extract speech & silence segments
    speech_segments: list[list[int]] = []
    silence_segments: list[list[int]] = []
    idx = 0
    while idx < n_frames:
        state = bool(smoothed[idx])
        end = idx
        while end < n_frames and bool(smoothed[end]) == state:
            end += 1
        start_ms = idx * HOP_MS
        end_ms = min(duration_ms, end * HOP_MS + FRAME_MS)
        if state:
            if end_ms - start_ms >= 100:
                speech_segments.append([start_ms, end_ms])
        else:
            if end_ms - start_ms >= 300:
                silence_segments.append([start_ms, end_ms])
        idx = end

    effective_speech_ms = sum(e - s for s, e in speech_segments)
    first_speech_latency_ms = speech_segments[0][0] if speech_segments else duration_ms

    # Inter-speech pauses in the natural 0.5s~1.5s band
    internal_silences = [
        (s, e)
        for s, e in silence_segments
        if speech_segments and s >= speech_segments[0][0] and e <= speech_segments[-1][1]
    ]
    valid_pauses = [(s, e) for s, e in internal_silences if 450 <= (e - s) <= 1800]
    valid_pause_ms = sum(e - s for s, e in valid_pauses)
    valid_pause_ratio = round(valid_pause_ms / max(duration_ms, 1), 3)

    # Estimate F0 on active frames using true YIN CMNDF (octave-error resistant)
    min_lag = int(sr / 400)  # 400 Hz
    max_lag = int(sr / 75)   # 75 Hz
    f0_values: list[tuple[int, float]] = []
    win_w = max_lag
    for fi in range(0, n_frames, 2):
        if not smoothed[fi] or zcr[fi] > 0.35:
            continue
        start = fi * hop_len
        if start + win_w + max_lag >= len(samples):
            continue
        seg = samples[start : start + win_w + max_lag]
        # Difference function d(tau) for tau in [1..max_lag]
        base = seg[:win_w]
        energy = float(np.dot(base, base))
        if energy < 1e-6:
            continue
        diff = np.zeros(max_lag + 1, dtype=np.float32)
        for tau in range(1, max_lag + 1):
            delta = base - seg[tau : tau + win_w]
            diff[tau] = float(np.dot(delta, delta))
        # Cumulative mean normalized difference function (CMNDF)
        cmndf = np.ones(max_lag + 1, dtype=np.float32)
        running_sum = 0.0
        for tau in range(1, max_lag + 1):
            running_sum += float(diff[tau])
            cmndf[tau] = (diff[tau] * tau / running_sum) if running_sum > 1e-9 else 1.0
        # Pick first local minimum below threshold (0.20) in [min_lag..max_lag]
        chosen_tau = None
        for tau in range(min_lag, max_lag):
            if cmndf[tau] < 0.20 and cmndf[tau] <= cmndf[tau + 1]:
                while tau + 1 < max_lag and cmndf[tau + 1] < cmndf[tau]:
                    tau += 1
                chosen_tau = tau
                break
        if chosen_tau is None:
            sub = cmndf[min_lag : max_lag + 1]
            best_rel = int(np.argmin(sub))
            if float(sub[best_rel]) < 0.35:
                chosen_tau = min_lag + best_rel
        if chosen_tau:
            hz = sr / chosen_tau
            if 75.0 <= hz <= 400.0:
                f0_values.append((fi * HOP_MS, float(hz)))

    if len(f0_values) >= 5:
        all_hz = np.array([v for _, v in f0_values], dtype=np.float32)
        f0_median = float(np.median(all_hz))
        f0_iqr = float(np.percentile(all_hz, 75) - np.percentile(all_hz, 25))
        first_15 = [v for t, v in f0_values if t <= 15000]
        rest = [v for t, v in f0_values if t > 15000]
        if first_15 and rest:
            f0_first_ratio = float(np.median(first_15) / max(np.median(rest), 1.0))
        else:
            f0_first_ratio = 1.0
    else:
        f0_median = 0.0
        f0_iqr = 0.0
        f0_first_ratio = 1.0

    voiced_rms = rms[smoothed]
    rms_cv = float(np.std(voiced_rms) / (np.mean(voiced_rms) + 1e-9)) if len(voiced_rms) > 3 else 0.0

    if f0_median == 0.0:
        pitch_level = "balanced"
    elif f0_iqr < 14.0:
        pitch_level = "flat"
    elif f0_first_ratio > 1.16 or f0_iqr > 85.0:
        pitch_level = "high_tense"
    else:
        pitch_level = "balanced"

    return {
        "duration_ms": duration_ms,
        "effective_speech_ms": effective_speech_ms,
        "first_speech_latency_ms": first_speech_latency_ms,
        "speech_segments": speech_segments,
        "silence_segments": silence_segments,
        "valid_pause_count": len(valid_pauses),
        "valid_pause_ratio": valid_pause_ratio,
        "f0_median_hz": round(f0_median, 1),
        "f0_iqr_hz": round(f0_iqr, 1),
        "f0_first_15s_ratio": round(f0_first_ratio, 3),
        "pitch_variation_level": pitch_level,
        "rms_cv": round(rms_cv, 3),
    }


def snap_clip_bounds(
    raw_start_ms: int,
    raw_end_ms: int,
    silence_segments: list[list[int]],
    duration_ms: int,
    snap_window_ms: int = 350,
    min_clip_ms: int = 4000,
    max_clip_ms: int = 11000,
) -> tuple[int, int]:
    """Snap clip boundaries to the nearest silence valley within +-350ms to prevent word cutting."""
    start_ms = max(0, min(raw_start_ms, max(0, duration_ms - 1000)))
    end_ms = max(start_ms + 1000, min(raw_end_ms, duration_ms))

    # Enforce 4s~11s window softly when audio is long enough
    if end_ms - start_ms < min_clip_ms and duration_ms >= min_clip_ms:
        pad = (min_clip_ms - (end_ms - start_ms)) // 2
        start_ms = max(0, start_ms - pad)
        end_ms = min(duration_ms, start_ms + min_clip_ms)
    elif end_ms - start_ms > max_clip_ms:
        end_ms = start_ms + max_clip_ms

    # Collect silence midpoints as valley candidates
    valleys = [int((s + e) / 2) for s, e in silence_segments]

    def nearest_valley(target: int) -> int:
        best = target
        best_dist = snap_window_ms + 1
        for v in valleys:
            dist = abs(v - target)
            if dist <= snap_window_ms and dist < best_dist:
                best_dist = dist
                best = v
        return best

    snapped_start = max(0, nearest_valley(start_ms) - 80)
    snapped_end = min(duration_ms, nearest_valley(end_ms) + 80)
    if snapped_end - snapped_start < 1500:
        snapped_start, snapped_end = start_ms, end_ms
    return int(snapped_start), int(snapped_end)


def slice_audio_clip(
    wav_path: Path,
    start_ms: int,
    end_ms: int,
    out_mp3_path: Path,
) -> Path:
    """Slice a clean 5~10s clip from 16kHz WAV to compact MP3 using ffmpeg."""
    ffmpeg = _find_ffmpeg()
    start_s = max(0.0, start_ms / 1000.0)
    dur_s = max(0.8, (end_ms - start_ms) / 1000.0)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_s:.3f}",
        "-t",
        f"{dur_s:.3f}",
        "-i",
        str(wav_path),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "64k",
        str(out_mp3_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if proc.returncode != 0 or not out_mp3_path.exists():
        raise RuntimeError(f"切片裁剪失败: {proc.stderr.strip()[:200]}")
    return out_mp3_path
