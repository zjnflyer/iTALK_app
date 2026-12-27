"""Pure-Python Acoustic DSP & WAV audio processing engine (zero numpy / zero ffmpeg).

Uses only Python standard library modules (``array``, ``math``, ``operator``,
``shutil``, ``sys``, ``wave``) so it runs identically on local dev machines and
inside strict serverless containers (EdgeOne Makers Python 3.10) without native
OpenBLAS/C-extension ELF alignment issues.

Capabilities:
- WAV normalizer (8/16/24/32-bit PCM, mono/stereo, any sample rate -> 16kHz 16-bit Mono WAV)
- O(N) prefix-sum adaptive-noise-floor VAD: speech segments, pause gaps (>= 180ms),
  silence segments (>= 300ms), first-speech latency, effective speech duration,
  valid inter-sentence pause ratio (0.45s~1.8s)
- Fast YIN CMNDF pitch F0 estimation on voiced frames (75Hz~400Hz)
- RMS energy coefficient of variation (rms_cv)
- Adaptive silence-valley boundary snapping (respects complete sentence boundaries)
- Frame-accurate pure-Python ``wave`` clip slicing with 15ms click-free fade-in/fade-out
"""

from __future__ import annotations

import array
import math
import operator
import shutil
import sys
import wave
from pathlib import Path
from typing import Any, Sequence

SAMPLE_RATE = 16000
FRAME_MS = 20
HOP_MS = 10


def _decode_pcm_bytes(raw: bytes, sampwidth: int, channels: int) -> array.array:
    """Decode raw PCM bytes (1/2/3/4 bytes per sample) to float32 mono in [-1.0, 1.0]."""
    out = array.array("f")
    if sampwidth == 1:
        interleaved = [(b - 128.0) / 128.0 for b in raw]
    elif sampwidth == 2:
        usable = (len(raw) // 2) * 2
        ints = array.array("h")
        ints.frombytes(raw[:usable])
        if sys.byteorder != "little":
            ints.byteswap()
        inv = 1.0 / 32768.0
        interleaved = [v * inv for v in ints]
    elif sampwidth == 3:
        n_vals = len(raw) // 3
        inv = 1.0 / 8388608.0
        interleaved = []
        mv = memoryview(raw)
        for i in range(0, n_vals * 3, 3):
            v = mv[i] | (mv[i + 1] << 8) | (mv[i + 2] << 16)
            if v & 0x800000:
                v -= 0x1000000
            interleaved.append(v * inv)
    elif sampwidth == 4:
        usable = (len(raw) // 4) * 4
        ints = array.array("i")
        ints.frombytes(raw[:usable])
        if sys.byteorder != "little":
            ints.byteswap()
        inv = 1.0 / 2147483648.0
        interleaved = [v * inv for v in ints]
    else:
        raise ValueError(f"不支持的 WAV 位深: {sampwidth * 8}-bit")

    if channels > 1:
        n_frames = len(interleaved) // channels
        inv_ch = 1.0 / float(channels)
        for i in range(n_frames):
            base = i * channels
            s = 0.0
            for c in range(channels):
                s += interleaved[base + c]
            out.append(s * inv_ch)
    else:
        out.extend(interleaved)
    return out


def _resample_mono(samples: array.array, src_sr: int, dst_sr: int) -> array.array:
    """Resample mono float32 audio using O(N) box anti-aliasing + linear interpolation."""
    n = len(samples)
    if src_sr == dst_sr or n == 0:
        return samples

    ratio = src_sr / float(dst_sr)
    work = samples
    if ratio > 1.25:
        win = max(2, int(round(ratio)))
        half = win // 2
        # O(N) prefix-sum moving-average low-pass filter
        prefix = [0.0] * (n + 1)
        acc = 0.0
        for i, v in enumerate(samples):
            acc += v
            prefix[i + 1] = acc
        filtered = array.array("f")
        for i in range(n):
            lo = i - half
            if lo < 0:
                lo = 0
            hi = lo + win
            if hi > n:
                hi = n
            filtered.append((prefix[hi] - prefix[lo]) / float(hi - lo))
        work = filtered

    dst_len = max(1, int(round(n * dst_sr / float(src_sr))))
    if dst_len == 1 or n == 1:
        return array.array("f", [work[0]] * dst_len)

    scale = (n - 1) / float(dst_len - 1)
    out = array.array("f")
    for i in range(dst_len):
        pos = i * scale
        lo = int(pos)
        hi = lo + 1 if lo + 1 < n else lo
        frac = pos - lo
        out.append(work[lo] * (1.0 - frac) + work[hi] * frac)
    return out


def _write_wav16k(output_wav_path: Path, samples: Sequence[float], sr: int = SAMPLE_RATE) -> Path:
    pcm16 = array.array("h")
    for v in samples:
        if v > 1.0:
            v = 1.0
        elif v < -1.0:
            v = -1.0
        pcm16.append(int(round(v * 32767.0)))
    if sys.byteorder != "little":
        pcm16.byteswap()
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


def load_wav_mono(wav_path: Path) -> tuple[array.array, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        sampwidth = wf.getsampwidth()
        channels = wf.getnchannels()
        raw = wf.readframes(n_frames)
    samples = _decode_pcm_bytes(raw, sampwidth, channels)
    return samples, sr


def _percentile_sorted(sorted_vals: Sequence[float], pct: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return float(sorted_vals[0])
    pos = (pct / 100.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _median(vals: Sequence[float]) -> float:
    if not vals:
        return 0.0
    return _percentile_sorted(sorted(vals), 50.0)


def analyze_acoustics(wav_path: Path) -> dict[str, Any]:
    """Run full frame-level VAD, Pitch F0 (YIN CMNDF), and RMS dynamics analysis."""
    samples, sr = load_wav_mono(wav_path)
    n_samples = len(samples)
    duration_ms = int(round(n_samples / sr * 1000))
    if duration_ms < 200 or n_samples < int(sr * 0.2):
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

    frame_len = max(2, int(sr * FRAME_MS / 1000))
    hop_len = max(1, int(sr * HOP_MS / 1000))
    n_frames = max(1, 1 + (n_samples - frame_len) // hop_len)

    # O(N) prefix sums for frame RMS and ZCR
    sq_prefix = [0.0] * (n_samples + 1)
    zc_prefix = [0] * (n_samples + 1)
    sq_acc = 0.0
    zc_acc = 0
    prev = samples[0]
    sq_acc += prev * prev
    sq_prefix[1] = sq_acc
    for i in range(1, n_samples):
        cur = samples[i]
        sq_acc += cur * cur
        sq_prefix[i + 1] = sq_acc
        if (prev < 0.0 and cur > 0.0) or (prev > 0.0 and cur < 0.0):
            zc_acc += 1
        zc_prefix[i + 1] = zc_acc
        prev = cur

    inv_frame = 1.0 / float(frame_len)
    inv_zc = 1.0 / float(max(1, frame_len - 1))
    rms = [0.0] * n_frames
    zcr = [0.0] * n_frames
    for i in range(n_frames):
        s0 = i * hop_len
        s1 = s0 + frame_len
        rms[i] = math.sqrt((sq_prefix[s1] - sq_prefix[s0]) * inv_frame + 1e-12)
        zcr[i] = (zc_prefix[s1] - zc_prefix[s0]) * inv_zc

    # Adaptive noise floor based on 15th percentile RMS
    rms_sorted = sorted(rms)
    noise_floor = _percentile_sorted(rms_sorted, 15.0)
    peak_rms = _percentile_sorted(rms_sorted, 95.0)
    thresh = max(0.012, noise_floor * 2.4, peak_rms * 0.14)
    if peak_rms < 0.02:
        thresh = max(0.004, peak_rms * 0.35)

    smoothed = [r > thresh for r in rms]
    # Smooth tiny gaps (< 140ms) inside active speech
    max_gap_frames = 14
    i = 0
    while i < n_frames:
        if not smoothed[i]:
            j = i
            while j < n_frames and not smoothed[j]:
                j += 1
            if i > 0 and j < n_frames and (j - i) <= max_gap_frames:
                for k in range(i, j):
                    smoothed[k] = True
            i = j
        else:
            i += 1

    # Extract speech segments, fine pause gaps (>= 180ms for alignment), and silences (>= 300ms)
    speech_segments: list[list[int]] = []
    silence_segments: list[list[int]] = []
    pause_gaps: list[list[int]] = []
    idx = 0
    while idx < n_frames:
        state = smoothed[idx]
        end = idx
        while end < n_frames and smoothed[end] == state:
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

    # Fast pure-Python YIN CMNDF F0 estimator (decimated to ~8kHz when sr >= 16kHz,
    # evenly subsampling up to ~180 voiced frames to stay < 150ms even for 90s audio).
    decim = 2 if sr >= 16000 else 1
    sr_eff = sr / float(decim)
    min_lag = max(2, int(sr_eff / 400.0))  # 400 Hz
    max_lag = int(sr_eff / 75.0)           # 75 Hz
    win_w = max_lag
    raw_need = (win_w + max_lag + 1) * decim

    voiced_candidates = [
        fi
        for fi in range(0, n_frames, 2)
        if smoothed[fi] and zcr[fi] <= 0.35 and (fi * hop_len + raw_need) < n_samples
    ]
    max_f0_frames = 180
    if len(voiced_candidates) > max_f0_frames:
        step = len(voiced_candidates) / float(max_f0_frames)
        voiced_candidates = [
            voiced_candidates[int(k * step)] for k in range(max_f0_frames)
        ]

    mul = operator.mul
    f0_values: list[tuple[int, float]] = []
    for fi in voiced_candidates:
        start = fi * hop_len
        seg = samples[start : start + raw_need : decim]
        if len(seg) < win_w + max_lag + 1:
            continue
        base = seg[:win_w]
        energy_base = sum(map(mul, base, base))
        if energy_base < 1e-6:
            continue
        # Running energy of shifted window seg[tau : tau + win_w]
        diff = [0.0] * (max_lag + 1)
        e_shift = energy_base
        for tau in range(1, max_lag + 1):
            old_v = seg[tau - 1]
            new_v = seg[tau + win_w - 1]
            e_shift += new_v * new_v - old_v * old_v
            cross = sum(map(mul, base, seg[tau : tau + win_w]))
            d = energy_base + e_shift - 2.0 * cross
            diff[tau] = d if d > 0.0 else 0.0

        cmndf = [1.0] * (max_lag + 1)
        running_sum = 0.0
        for tau in range(1, max_lag + 1):
            running_sum += diff[tau]
            cmndf[tau] = (diff[tau] * tau / running_sum) if running_sum > 1e-9 else 1.0

        chosen_tau = None
        for tau in range(min_lag, max_lag):
            if cmndf[tau] < 0.20 and cmndf[tau] <= cmndf[tau + 1]:
                while tau + 1 < max_lag and cmndf[tau + 1] < cmndf[tau]:
                    tau += 1
                chosen_tau = tau
                break
        if chosen_tau is None:
            best_tau = min_lag
            best_val = cmndf[min_lag]
            for tau in range(min_lag + 1, max_lag + 1):
                v = cmndf[tau]
                if v < best_val:
                    best_val = v
                    best_tau = tau
            if best_val < 0.35:
                chosen_tau = best_tau
        if chosen_tau:
            hz = sr_eff / chosen_tau
            if 75.0 <= hz <= 400.0:
                f0_values.append((fi * HOP_MS, float(hz)))

    if len(f0_values) >= 5:
        all_hz_sorted = sorted(v for _, v in f0_values)
        f0_median = _percentile_sorted(all_hz_sorted, 50.0)
        f0_iqr = _percentile_sorted(all_hz_sorted, 75.0) - _percentile_sorted(all_hz_sorted, 25.0)
        first_15 = [v for t, v in f0_values if t <= 15000]
        rest = [v for t, v in f0_values if t > 15000]
        if first_15 and rest:
            f0_first_ratio = _median(first_15) / max(_median(rest), 1.0)
        else:
            f0_first_ratio = 1.0
    else:
        f0_median = 0.0
        f0_iqr = 0.0
        f0_first_ratio = 1.0

    voiced_rms = [rms[i] for i in range(n_frames) if smoothed[i]]
    if len(voiced_rms) > 3:
        mean_r = sum(voiced_rms) / float(len(voiced_rms))
        var_r = sum((v - mean_r) ** 2 for v in voiced_rms) / float(len(voiced_rms))
        rms_cv = math.sqrt(var_r) / (mean_r + 1e-9)
    else:
        rms_cv = 0.0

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

    if min_clip_ms is not None and end_ms - start_ms < min_clip_ms and duration_ms >= min_clip_ms:
        pad = (min_clip_ms - (end_ms - start_ms)) // 2
        start_ms = max(0, start_ms - pad)
        end_ms = min(duration_ms, start_ms + min_clip_ms)
    if max_clip_ms is not None and end_ms - start_ms > max_clip_ms:
        end_ms = start_ms + max_clip_ms

    valleys = [int((s + e) / 2) for s, e in silence_segments]

    def snap_start(target: int) -> int:
        for s, e in silence_segments:
            if s <= target <= e:
                return max(s, e - pad_before_ms)
        best = None
        best_dist = snap_window_ms + 1
        for s, e in silence_segments:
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
        for s, e in silence_segments:
            if s <= target <= e:
                return min(e, s + pad_after_ms)
        best = None
        best_dist = snap_window_ms + 1
        for s, e in silence_segments:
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

    if prev_end_ms is not None and snapped_start < prev_end_ms:
        snapped_start = max(prev_end_ms, min(start_ms, prev_end_ms + 40))
    if next_start_ms is not None and snapped_end > next_start_ms:
        snapped_end = min(next_start_ms, max(end_ms, next_start_ms - 40))

    if snapped_end - snapped_start < 600:
        snapped_start, snapped_end = start_ms, end_ms
    return int(snapped_start), int(snapped_end)


def slice_audio_clip(
    audio_path: Path,
    start_ms: int,
    end_ms: int,
    out_audio_path: Path,
) -> Path:
    """Slice an exact adaptive clip (zero-reencode frame slice for MP3, pure wave for WAV)."""
    if detect_audio_format(audio_path) == "mp3":
        return slice_mp3_clip(audio_path, start_ms, end_ms, out_audio_path)
    return slice_wav_clip(audio_path, start_ms, end_ms, out_audio_path)


def slice_wav_clip(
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
        channels = wf.getchannels() if hasattr(wf, "getchannels") else wf.getnchannels()
        start_frame = max(0, min(n_frames - 1, int(round(max(0, start_ms) * sr / 1000.0))))
        end_frame = max(start_frame + int(sr * 0.4), min(n_frames, int(round(max(0, end_ms) * sr / 1000.0))))
        wf.setpos(start_frame)
        raw = wf.readframes(end_frame - start_frame)

    samples = _decode_pcm_bytes(raw, sampwidth, channels)
    n = len(samples)
    if n == 0:
        raise RuntimeError("切片裁剪失败：目标区间为空")

    # Apply subtle 15ms linear fade-in / fade-out to prevent click artifacts
    fade_len = min(int(sr * 0.015), n // 6)
    if fade_len > 1:
        denom = float(fade_len - 1)
        for i in range(fade_len):
            g = i / denom
            samples[i] *= g
            samples[n - 1 - i] *= g

    return _write_wav16k(out_wav_path, samples, sr)


# ---------------------------------------------------------------------------
# Pure-Python MPEG Layer 3 (MP3) frame parser & zero-reencode slicer
# ---------------------------------------------------------------------------

_MP3_BITRATES_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_MP3_BITRATES_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_MP3_SAMPLERATES = {
    3: [44100, 48000, 32000, 0],   # MPEG-1
    2: [22050, 24000, 16000, 0],   # MPEG-2
    0: [11025, 12000, 8000, 0],    # MPEG-2.5
}


def detect_audio_format(path: Path) -> str:
    """Return 'mp3' or 'wav' based on file magic bytes (fallback to extension)."""
    try:
        with path.open("rb") as f:
            hdr = f.read(12)
    except OSError:
        return "mp3" if path.suffix.lower() == ".mp3" else "wav"
    if len(hdr) >= 12 and hdr[:4] == b"RIFF" and hdr[8:12] == b"WAVE":
        return "wav"
    if hdr[:3] == b"ID3":
        return "mp3"
    if len(hdr) >= 2 and hdr[0] == 0xFF and (hdr[1] & 0xE0) == 0xE0:
        return "mp3"
    return "mp3" if path.suffix.lower() == ".mp3" else "wav"


def _skip_id3v2(data: bytes) -> int:
    if len(data) >= 10 and data[:3] == b"ID3":
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        return min(len(data), 10 + size)
    return 0


def parse_mp3_frames(data: bytes) -> list[tuple[int, int, float, float]]:
    """Parse MPEG Layer 3 frames into [(byte_start, byte_end, start_ms, end_ms), ...]."""
    end_limit = len(data)
    if end_limit >= 128 and data[end_limit - 128 : end_limit - 125] == b"TAG":
        end_limit -= 128

    pos = _skip_id3v2(data)
    frames: list[tuple[int, int, float, float]] = []
    cur_ms = 0.0

    while pos + 4 <= end_limit:
        b0 = data[pos]
        b1 = data[pos + 1]
        if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
            pos += 1
            continue
        version_id = (b1 >> 3) & 0x03
        layer_id = (b1 >> 1) & 0x03
        if version_id == 1 or layer_id != 1:  # Layer III only (bits == 01)
            pos += 1
            continue
        b2 = data[pos + 2]
        bitrate_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        padding = (b2 >> 1) & 0x01
        if bitrate_idx in (0, 15) or sr_idx == 3:
            pos += 1
            continue
        sr = _MP3_SAMPLERATES[version_id][sr_idx]
        if version_id == 3:  # MPEG-1
            br = _MP3_BITRATES_V1_L3[bitrate_idx]
            samples_per_frame = 1152
            frame_len = int((144000 * br) // sr) + padding
        else:  # MPEG-2 / 2.5
            br = _MP3_BITRATES_V2_L3[bitrate_idx]
            samples_per_frame = 576
            frame_len = int((72000 * br) // sr) + padding
        if frame_len <= 4 or pos + frame_len > end_limit:
            # Allow stopping gracefully on trailing partial byte
            if pos + frame_len > end_limit:
                break
            pos += 1
            continue
        dur_ms = (samples_per_frame * 1000.0) / float(sr)
        frames.append((pos, pos + frame_len, cur_ms, cur_ms + dur_ms))
        cur_ms += dur_ms
        pos += frame_len

    return frames


def validate_mp3_file(input_path: Path, output_mp3_path: Path) -> int:
    """Validate an uploaded MP3 file and return its exact duration in ms."""
    data = input_path.read_bytes()
    frames = parse_mp3_frames(data)
    if len(frames) < 3:
        raise RuntimeError("MP3 文件无效或录音过短，请重新录制。")
    dur_ms = int(round(frames[-1][3]))
    if dur_ms < 250:
        raise RuntimeError("录音时长过短，请重新录制。")
    if input_path.resolve() != output_mp3_path.resolve():
        output_mp3_path.parent.mkdir(parents=True, exist_ok=True)
        output_mp3_path.write_bytes(data)
    return dur_ms


def get_audio_duration_ms(audio_path: Path) -> int:
    """Return exact duration in ms for either WAV or MP3 without external tools."""
    if detect_audio_format(audio_path) == "mp3":
        frames = parse_mp3_frames(audio_path.read_bytes())
        return int(round(frames[-1][3])) if frames else 0
    try:
        with wave.open(str(audio_path), "rb") as wf:
            return int(round(wf.getnframes() * 1000.0 / max(wf.getframerate(), 1)))
    except Exception:
        return 0


def slice_mp3_clip(
    mp3_path: Path,
    start_ms: int,
    end_ms: int,
    out_mp3_path: Path,
) -> Path:
    """Slice an MP3 file at exact MPEG Layer 3 frame boundaries (zero re-encoding)."""
    data = mp3_path.read_bytes()
    frames = parse_mp3_frames(data)
    if not frames:
        raise RuntimeError("MP3 切片失败：未检测到有效帧")

    total_ms = frames[-1][3]
    s_ms = max(0.0, min(float(start_ms), max(0.0, total_ms - 100.0)))
    e_ms = max(s_ms + 300.0, min(float(end_ms), total_ms))

    chosen = [f for f in frames if f[3] > s_ms and f[2] < e_ms]
    if not chosen:
        chosen = [frames[0]]

    out_bytes = data[chosen[0][0] : chosen[-1][1]]
    out_mp3_path.parent.mkdir(parents=True, exist_ok=True)
    out_mp3_path.write_bytes(out_bytes)
    return out_mp3_path


def split_wav_on_pauses(
    wav_path: Path,
    out_dir: Path,
    *,
    target_chunk_s: float = 25.0,
    min_chunk_s: float = 12.0,
    max_chunk_s: float = 34.0,
    acoustics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Split a long WAV or MP3 cleanly on real pause midpoints for reliable chunked ASR retry."""
    fmt = detect_audio_format(wav_path)
    if acoustics is not None:
        ac = acoustics
    elif fmt == "mp3":
        dur = get_audio_duration_ms(wav_path)
        ac = {"duration_ms": dur, "pause_gaps": [], "silence_segments": []}
    else:
        ac = analyze_acoustics(wav_path)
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
                score = gap_dur * 2.2 - abs(mid - ideal) * 0.12
                if score > best_score:
                    best_score = score
                    best_mid = mid

        if best_mid is None:
            best_mid = max(win_lo, min(win_hi, ideal))
        split_points.append(best_mid)
        cursor = best_mid

    split_points.append(duration_ms)

    if len(split_points) >= 3 and (split_points[-1] - split_points[-2]) < 4000:
        split_points.pop(-2)

    ext = ".mp3" if fmt == "mp3" else ".wav"
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[dict[str, Any]] = []
    for idx in range(len(split_points) - 1):
        s_ms = int(split_points[idx])
        e_ms = int(split_points[idx + 1])
        chunk_path = out_dir / f"chunk_{idx:02d}{ext}"
        slice_audio_clip(wav_path, s_ms, e_ms, chunk_path)
        chunks.append({"path": chunk_path, "start_ms": s_ms, "end_ms": e_ms})
    return chunks
