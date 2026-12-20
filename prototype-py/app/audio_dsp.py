"""Pure-Python Acoustic DSP & WAV audio processing engine (ffmpeg-free, EdgeOne-ready).

Capabilities:
- Pure stdlib `wave` + `numpy` WAV normalizer (8/16/24/32-bit PCM, mono/stereo, any sample rate -> 16kHz 16-bit Mono WAV)
- Adaptive-noise-floor VAD: speech segments, pause gaps (>= 180ms), silence segments (>= 300ms),
  first-speech latency, effective speech duration, valid inter-sentence pause ratio (0.45s~1.8s)
- Pitch F0 estimation via true YIN CMNDF on voiced frames (75Hz~400Hz)
- RMS energy coefficient of variation (rms_cv)
- Adaptive silence-valley boundary snapping (respects complete sentence boundaries without fixed 10s padding/chopping)
- Frame-accurate pure-Python `wave` clip slicing with 15ms click-free fade-in/fade-out
"""

from __future__ import annotations

import shutil
import wave
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 20
HOP_MS = 10


def _decode_pcm_bytes(raw: bytes, sampwidth: int, channels: int) -> np.ndarray:
    """Decode raw PCM bytes (1/2/3/4 bytes per sample) to float32 mono in [-1.0, 1.0]."""
    if sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 3:
        arr = np.frombuffer(raw, dtype=np.uint8)
        n_vals = len(arr) // 3
        arr = arr[: n_vals * 3].reshape(-1, 3)
        signed = (
            arr[:, 0].astype(np.int32)
            | (arr[:, 1].astype(np.int32) << 8)
            | (arr[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        samples = signed.astype(np.float32) / 8388608.0
    elif sampwidth == 4:
        samples = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"不支持的 WAV 位深: {sampwidth * 8}-bit")

    if channels > 1:
        usable = (len(samples) // channels) * channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1)
    return samples


def _resample_mono(samples: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Resample mono float32 audio cleanly using box anti-aliasing + linear interpolation."""
    if src_sr == dst_sr or len(samples) == 0:
        return samples
    # Apply light moving-average low-pass filter when downsampling to prevent aliasing
    ratio = src_sr / float(dst_sr)
    work = samples
    if ratio > 1.25:
        win = max(2, int(round(ratio)))
        kernel = np.ones(win, dtype=np.float32) / float(win)
        work = np.convolve(samples, kernel, mode="same").astype(np.float32)
    dst_len = max(1, int(round(len(work) * dst_sr / float(src_sr))))
    src_x = np.linspace(0.0, len(work) - 1, num=len(work), dtype=np.float64)
    dst_x = np.linspace(0.0, len(work) - 1, num=dst_len, dtype=np.float64)
    return np.interp(dst_x, src_x, work).astype(np.float32)


def _write_wav16k(output_wav_path: Path, samples: np.ndarray, sr: int = SAMPLE_RATE) -> Path:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = np.round(clipped * 32767.0).astype("<i2")
    output_wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return output_wav_path


def convert_to_wav16k(input_path: Path, output_wav_path: Path) -> Path:
    """Normalize any standard PCM WAV file to 16kHz, 16-bit, mono PCM WAV using pure Python `wave`."""
    header = input_path.read_bytes()[:12]
    if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        raise RuntimeError("仅支持标准 PCM WAV 音频格式（前端已直接录制 WAV，无需 ffmpeg 转码）。")

    try:
        with wave.open(str(input_path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sr = wf.getframerate()
            comptype = wf.getcomptype()
            n_frames = wf.getnframes()
            if comptype != "NONE":
                raise RuntimeError(f"不支持的压缩 WAV 编码: {comptype}")
            # Fast-path: already 16kHz / 16-bit / Mono PCM WAV
            if channels == 1 and sampwidth == 2 and sr == SAMPLE_RATE and n_frames > 0:
                if input_path.resolve() != output_wav_path.resolve():
                    output_wav_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(input_path, output_wav_path)
                return output_wav_path
            raw = wf.readframes(n_frames)
    except wave.Error as exc:
        raise RuntimeError(f"WAV 文件解析失败: {exc}") from exc

    samples = _decode_pcm_bytes(raw, sampwidth, channels)
    if len(samples) == 0:
        raise RuntimeError("音频内容为空，请重新录制。")
    resampled = _resample_mono(samples, sr, SAMPLE_RATE)
    return _write_wav16k(output_wav_path, resampled, SAMPLE_RATE)


def load_wav_mono(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        sampwidth = wf.getsampwidth()
        channels = wf.getnchannels()
        raw = wf.readframes(n_frames)
    samples = _decode_pcm_bytes(raw, sampwidth, channels)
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
            "pause_gaps": [[0, duration_ms]],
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

    # Extract speech segments, fine pause gaps (>= 180ms for alignment), and silences (>= 300ms)
    speech_segments: list[list[int]] = []
    silence_segments: list[list[int]] = []
    pause_gaps: list[list[int]] = []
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
            gap_ms = end_ms - start_ms
            if gap_ms >= 180:
                pause_gaps.append([start_ms, end_ms])
            if gap_ms >= 300:
                silence_segments.append([start_ms, end_ms])
        idx = end

    effective_speech_ms = sum(e - s for s, e in speech_segments)
    first_speech_latency_ms = speech_segments[0][0] if speech_segments else duration_ms

    # Inter-speech pauses in the natural 0.45s~1.8s band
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
        base = seg[:win_w]
        energy = float(np.dot(base, base))
        if energy < 1e-6:
            continue
        diff = np.zeros(max_lag + 1, dtype=np.float32)
        for tau in range(1, max_lag + 1):
            delta = base - seg[tau : tau + win_w]
            diff[tau] = float(np.dot(delta, delta))
        cmndf = np.ones(max_lag + 1, dtype=np.float32)
        running_sum = 0.0
        for tau in range(1, max_lag + 1):
            running_sum += float(diff[tau])
            cmndf[tau] = (diff[tau] * tau / running_sum) if running_sum > 1e-9 else 1.0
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
        "pause_gaps": pause_gaps,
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
    snap_window_ms: int = 450,
    pad_before_ms: int = 120,
    pad_after_ms: int = 160,
    prev_end_ms: int | None = None,
    next_start_ms: int | None = None,
    min_clip_ms: int | None = None,
    max_clip_ms: int | None = None,
) -> tuple[int, int]:
    """Adaptively snap clip boundaries to nearby silence valleys without cutting or bloating text.

    Unlike fixed 10s slicing, clip length naturally follows the selected sentence(s).
    Optional `prev_end_ms` and `next_start_ms` keep padding strictly inside surrounding pause gaps
    so audio never bleeds into neighboring sentences that are not in the displayed transcript.
    """
    start_ms = max(0, min(int(raw_start_ms), max(0, duration_ms - 600)))
    end_ms = max(start_ms + 600, min(int(raw_end_ms), duration_ms))

    # Optional hard bounds only when caller explicitly requests them
    if min_clip_ms is not None and end_ms - start_ms < min_clip_ms and duration_ms >= min_clip_ms:
        pad = (min_clip_ms - (end_ms - start_ms)) // 2
        start_ms = max(0, start_ms - pad)
        end_ms = min(duration_ms, start_ms + min_clip_ms)
    if max_clip_ms is not None and end_ms - start_ms > max_clip_ms:
        end_ms = start_ms + max_clip_ms

    # Collect silence midpoints and edges as valley candidates
    valleys = [int((s + e) / 2) for s, e in silence_segments]

    def snap_start(target: int) -> int:
        # If target already sits inside a silence gap, anchor gently before speech resumes
        for s, e in silence_segments:
            if s <= target <= e:
                return max(s, e - pad_before_ms)
        best = None
        best_dist = snap_window_ms + 1
        for s, e in silence_segments:
            # Prefer silence gap ending near target
            dist = abs(e - target)
            if dist <= snap_window_ms and dist < best_dist:
                best_dist = dist
                best = max(s, e - pad_before_ms)
        if best is not None:
            return best
        for v in valleys:
            dist = abs(v - target)
            if dist <= snap_window_ms and dist < best_dist:
                best_dist = dist
                best = v
        if best is not None:
            return best
        return max(0, target - pad_before_ms)

    def snap_end(target: int) -> int:
        # If target already sits inside a silence gap, keep a natural trailing tail
        for s, e in silence_segments:
            if s <= target <= e:
                return min(e, s + pad_after_ms)
        best = None
        best_dist = snap_window_ms + 1
        for s, e in silence_segments:
            # Prefer silence gap starting near target
            dist = abs(s - target)
            if dist <= snap_window_ms and dist < best_dist:
                best_dist = dist
                best = min(e, s + pad_after_ms)
        if best is not None:
            return best
        for v in valleys:
            dist = abs(v - target)
            if dist <= snap_window_ms and dist < best_dist:
                best_dist = dist
                best = v
        if best is not None:
            return best
        return min(duration_ms, target + pad_after_ms)

    snapped_start = max(0, snap_start(start_ms))
    snapped_end = min(duration_ms, snap_end(end_ms))

    # Prevent bleeding into adjacent sentences when boundaries are known
    if prev_end_ms is not None and snapped_start < prev_end_ms:
        snapped_start = max(prev_end_ms, min(start_ms, prev_end_ms + 40))
    if next_start_ms is not None and snapped_end > next_start_ms:
        snapped_end = min(next_start_ms, max(end_ms, next_start_ms - 40))

    if snapped_end - snapped_start < 600:
        snapped_start, snapped_end = start_ms, end_ms
    return int(snapped_start), int(snapped_end)


def slice_audio_clip(
    wav_path: Path,
    start_ms: int,
    end_ms: int,
    out_wav_path: Path,
) -> Path:
    """Slice an exact adaptive clip from 16kHz WAV to clean PCM WAV using pure Python `wave`."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        sampwidth = wf.getsampwidth()
        channels = wf.getnchannels()
        start_frame = max(0, min(n_frames - 1, int(round(max(0, start_ms) * sr / 1000.0))))
        end_frame = max(start_frame + int(sr * 0.4), min(n_frames, int(round(max(0, end_ms) * sr / 1000.0))))
        wf.setpos(start_frame)
        raw = wf.readframes(end_frame - start_frame)

    samples = _decode_pcm_bytes(raw, sampwidth, channels)
    if len(samples) == 0:
        raise RuntimeError("切片裁剪失败：目标区间为空")

    # Apply subtle 15ms linear fade-in / fade-out to prevent click artifacts
    fade_len = min(int(sr * 0.015), len(samples) // 6)
    if fade_len > 1:
        ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        samples[:fade_len] *= ramp
        samples[-fade_len:] *= ramp[::-1]

    return _write_wav16k(out_wav_path, samples, sr)


def split_wav_on_pauses(
    wav_path: Path,
    out_dir: Path,
    *,
    target_chunk_s: float = 25.0,
    min_chunk_s: float = 12.0,
    max_chunk_s: float = 34.0,
    acoustics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Split a long WAV cleanly on real pause midpoints for reliable chunked ASR retry.

    Returns a list of `{"path": Path, "start_ms": int, "end_ms": int}` covering `[0, duration_ms]`.
    Never cuts inside a spoken word when a pause gap exists inside the search window.
    """
    ac = acoustics if acoustics is not None else analyze_acoustics(wav_path)
    duration_ms = int(ac.get("duration_ms") or 0)
    if duration_ms <= int(max_chunk_s * 1000):
        return [{"path": wav_path, "start_ms": 0, "end_ms": duration_ms}]

    gaps: list[list[int]] = ac.get("pause_gaps") or ac.get("silence_segments") or []
    target_ms = int(target_chunk_s * 1000)
    min_ms = int(min_chunk_s * 1000)
    max_ms = int(max_chunk_s * 1000)

    split_points: list[int] = [0]
    cursor = 0
    while duration_ms - cursor > max_ms:
        win_lo = cursor + min_ms
        win_hi = min(duration_ms - max(4000, min_ms // 2), cursor + max_ms)
        ideal = cursor + target_ms

        best_mid = None
        best_score = float("-inf")
        for gs, ge in gaps:
            mid = int((gs + ge) // 2)
            if win_lo <= mid <= win_hi:
                gap_dur = max(0, int(ge - gs))
                # Strongly favor longer breath pauses while staying near target chunk length
                score = gap_dur * 2.2 - abs(mid - ideal) * 0.12
                if score > best_score:
                    best_score = score
                    best_mid = mid

        if best_mid is None:
            # No pause inside window: split evenly near target
            best_mid = max(win_lo, min(win_hi, ideal))
        split_points.append(best_mid)
        cursor = best_mid

    split_points.append(duration_ms)

    # Merge a tiny trailing tail (< 4s) into the previous chunk if it stays reasonable
    if len(split_points) >= 3 and (split_points[-1] - split_points[-2]) < 4000:
        split_points.pop(-2)

    out_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[dict[str, Any]] = []
    for idx in range(len(split_points) - 1):
        s_ms = int(split_points[idx])
        e_ms = int(split_points[idx + 1])
        chunk_path = out_dir / f"chunk_{idx:02d}.wav"
        slice_audio_clip(wav_path, s_ms, e_ms, chunk_path)
        chunks.append({"path": chunk_path, "start_ms": s_ms, "end_ms": e_ms})
    return chunks
