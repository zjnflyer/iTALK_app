"""Core rule engine + acoustic-text fusion evaluator + slice builder."""

from __future__ import annotations

import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from . import ai_clients, audio_dsp, db, obs_log, storage

# Filler word dictionary (Chinese + English spoken fillers)
FILLER_PATTERNS: list[tuple[str, str]] = [
    ("那个", r"那个"),
    ("然后", r"然后"),
    ("就是", r"就是说?"),
    ("其实", r"其实"),
    ("怎么说", r"怎么说呢?"),
    ("嗯", r"嗯+"),
    ("呃", r"呃+"),
    ("啊", r"(?:^|[，。！？\s])啊(?=[，。！？\s])"),
    ("um", r"\bum+\b"),
    ("uh", r"\buh+\b"),
    ("er", r"\ber+\b"),
    ("like", r"\blike\b"),
    ("you know", r"\byou\s+know\b"),
    ("I mean", r"\bi\s+mean\b"),
    ("kind of", r"\bkind\s+of\b|\bkinda\b"),
    ("sort of", r"\bsort\s+of\b|\bsorta\b"),
    ("actually", r"\bactually\b"),
    ("basically", r"\bbasically\b"),
]

# Pre-apology phrases checked in the opening 15 seconds (M28, Chinese + English)
PRE_APOLOGY_REGEXES: list[str] = [
    r"不好意思",
    r"对不起",
    r"抱歉",
    r"没准备好",
    r"准备得?不充分",
    r"有点紧张",
    r"比较紧张",
    r"太紧张",
    r"可能讲得?不好",
    r"讲得?不好",
    r"随便说说",
    r"瞎说",
    r"没睡好",
    r"口才不好",
    r"表达不太好",
    r"\bsorry\b",
    r"\bapologi[sz]e\b",
    r"\bmy apologies\b",
    r"\b(?:a little|a bit|kind of|really|pretty|so)?\s*nervous\b",
    r"\bdid(?:n't| not)\s+(?:really\s+)?prepare\b",
    r"\bnot\s+(?:really\s+)?prepared\b",
    r"\bunprepared\b",
    r"\bwinging it\b",
    r"\bbad at (?:public )?speaking\b",
    r"\brambling\b",
    r"\bexcuse my\b",
]


def detect_speech_language(text: str) -> str:
    """Detect dominant spoken language: 'en', 'zh', or 'mixed'."""
    cjk_cnt = len(re.findall(r"[\u4e00-\u9fff]", text))
    en_cnt = len(re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text))
    if en_cnt >= 6 and cjk_cnt <= max(2, en_cnt * 0.15):
        return "en"
    if cjk_cnt >= 6 and en_cnt >= 6:
        return "mixed"
    return "zh"


def count_chinese_and_words(text: str) -> int:
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    en_words = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", text)
    return len(cjk) + len(en_words)


def _tokenize_for_twister(text: str) -> list[str]:
    """Tokenize into CJK characters and lowercased English words for bilingual M02 scoring."""
    return re.findall(r"[\u4e00-\u9fff]|[a-z0-9']+", text.lower())


def detect_fillers(text: str) -> dict[str, Any]:
    counts: dict[str, int] = {}
    total = 0
    for label, pat in FILLER_PATTERNS:
        matches = re.findall(pat, text, flags=re.IGNORECASE)
        if matches:
            counts[label] = len(matches)
            total += len(matches)
    details = [f"{k}({v})" for k, v in sorted(counts.items(), key=lambda x: -x[1])]
    return {"filler_words_count": total, "filler_details": details, "counts_map": counts}


def _spoken_weight(text: str) -> float:
    """Estimate spoken syllable/duration weight accurately for Chinese, English, or mixed text."""
    cjk_cnt = len(re.findall(r"[\u4e00-\u9fff]", text))
    digit_cnt = len(re.findall(r"\d", text))
    en_words = re.findall(r"[A-Za-z]+", text)
    en_syllables = 0.0
    for w in en_words:
        # Approximate English syllable count via vowel clusters
        groups = re.findall(r"[aeiouy]+", w.lower())
        syl = max(1, len(groups))
        if w.lower().endswith("e") and syl > 1:
            syl -= 1
        en_syllables += syl * 0.85
    minor_punct = len(re.findall(r"[，,、；;：:]", text)) * 0.55
    return max(1.5, cjk_cnt + digit_cnt + en_syllables + minor_punct)


def _voiced_to_wall_ms(target_voiced_ms: float, speech_segs: list[list[int]]) -> int:
    """Map cumulative active-speech time (excluding pauses) back to exact wall-clock ms."""
    if not speech_segs:
        return int(round(max(0.0, target_voiced_ms)))
    rem = max(0.0, target_voiced_ms)
    for s, e in speech_segs:
        span = max(0, e - s)
        if rem <= span:
            return int(round(s + rem))
        rem -= span
    return int(speech_segs[-1][1])


def _wall_to_voiced_ms(wall_ms: float, speech_segs: list[list[int]]) -> float:
    """Map wall-clock ms to cumulative active-speech ms."""
    if not speech_segs:
        return max(0.0, wall_ms)
    acc = 0.0
    for s, e in speech_segs:
        if wall_ms <= s:
            return acc
        if wall_ms <= e:
            return acc + (wall_ms - s)
        acc += max(0, e - s)
    return acc


def _validate_omni_timestamps(
    raw_segments: list[dict[str, Any]],
    duration_ms: int,
    speech_segs: list[list[int]],
) -> list[tuple[int, int]] | None:
    """Verify whether OMNI self-reported timestamps are monotonic and consistent with VAD."""
    if len(raw_segments) < 2:
        return None
    if not all("start_s" in s and "end_s" in s and s.get("text") for s in raw_segments):
        return None
    bounds: list[tuple[int, int]] = []
    prev_end = -1
    for seg in raw_segments:
        try:
            s_ms = int(round(float(seg["start_s"]) * 1000))
            e_ms = int(round(float(seg["end_s"]) * 1000))
        except (TypeError, ValueError):
            return None
        if s_ms < 0 or e_ms <= s_ms + 150 or e_ms > duration_ms + 800:
            return None
        if prev_end >= 0 and s_ms < prev_end - 250:
            return None
        s_ms = max(prev_end if prev_end >= 0 else 0, s_ms)
        e_ms = min(duration_ms, max(s_ms + 200, e_ms))
        bounds.append((s_ms, e_ms))
        prev_end = e_ms

    active_start = speech_segs[0][0] if speech_segs else 0
    active_end = speech_segs[-1][1] if speech_segs else duration_ms
    active_span = max(1000, active_end - active_start)
    omni_span = bounds[-1][1] - bounds[0][0]
    if omni_span < active_span * 0.55:
        return None
    return bounds


def split_and_align_sentences(
    transcript: str,
    raw_segments: list[dict[str, Any]],
    acoustics: dict[str, Any],
    timestamp_source: str = "none",
) -> list[dict[str, Any]]:
    """Build numbered sentence list with precision VAD active-speech + pause-gap alignment."""
    duration_ms = max(1000, int(acoustics.get("duration_ms") or 1000))
    speech_segs: list[list[int]] = acoustics.get("speech_segments") or [[0, duration_ms]]
    pause_gaps: list[list[int]] = acoustics.get("pause_gaps") or acoustics.get("silence_segments") or []

    # 1. Dedicated acoustic ASR (e.g. StepFun) with verified acoustic timestamps
    if (
        timestamp_source == "asr"
        and raw_segments
        and all("start_s" in s and "end_s" in s and s.get("text") for s in raw_segments)
    ):
        result = []
        for idx, seg in enumerate(raw_segments, start=1):
            start_ms = max(0, int(round(float(seg["start_s"]) * 1000)))
            end_ms = min(duration_ms, max(start_ms + 300, int(round(float(seg["end_s"]) * 1000))))
            result.append(
                {
                    "id": idx,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "start_s": round(start_ms / 1000.0, 2),
                    "end_s": round(end_ms / 1000.0, 2),
                    "text": str(seg["text"]).strip(),
                }
            )
        return result

    # 2. Extract clean sentence texts (from OMNI segments or punctuation splitting)
    texts: list[str] = []
    omni_valid_bounds: list[tuple[int, int]] | None = None
    if raw_segments and all(s.get("text") for s in raw_segments):
        texts = [str(s["text"]).strip() for s in raw_segments if str(s.get("text", "")).strip()]
        if timestamp_source == "omni" and len(texts) == len(raw_segments):
            omni_valid_bounds = _validate_omni_timestamps(raw_segments, duration_ms, speech_segs)
    if not texts and transcript:
        parts = re.split(r"(?<=[。！？!?；;\n])", transcript.strip())
        texts = [p.strip() for p in parts if p.strip()]
        # If speaker produced one huge run-on sentence, split on commas for fine slicing
        if len(texts) <= 1 and len(transcript) > 45:
            parts = re.split(r"(?<=[，,])", transcript.strip())
            buf = ""
            merged: list[str] = []
            for p in parts:
                buf += p
                if len(buf) >= 18:
                    merged.append(buf.strip())
                    buf = ""
            if buf.strip():
                merged.append(buf.strip())
            if merged:
                texts = merged

    active_start = speech_segs[0][0] if speech_segs else 0
    active_end = speech_segs[-1][1] if speech_segs else duration_ms

    if not texts:
        return [
            {
                "id": 1,
                "start_ms": active_start,
                "end_ms": active_end,
                "start_s": round(active_start / 1000.0, 2),
                "end_s": round(active_end / 1000.0, 2),
                "text": transcript or "（未检测到清晰语音文本）",
            }
        ]

    if len(texts) == 1:
        return [
            {
                "id": 1,
                "start_ms": active_start,
                "end_ms": active_end,
                "start_s": round(active_start / 1000.0, 2),
                "end_s": round(active_end / 1000.0, 2),
                "text": texts[0],
            }
        ]

    # 3. Map bilingual spoken-syllable weights strictly onto active VAD speech timeline (excluding pauses!)
    total_voiced_ms = max(400.0, float(sum(max(0, e - s) for s, e in speech_segs)))
    weights = [_spoken_weight(t) for t in texts]
    total_w = sum(weights)

    # Expected cumulative voiced ms at each internal boundary b = 1 .. N-1
    target_voiced_bounds: list[float] = []
    cum_w = 0.0
    for idx in range(len(texts) - 1):
        cum_w += weights[idx]
        vad_voiced = total_voiced_ms * (cum_w / total_w)
        if omni_valid_bounds is not None:
            # Blend validated OMNI boundary with VAD syllable-rate boundary
            omni_mid_wall = 0.5 * (omni_valid_bounds[idx][1] + omni_valid_bounds[idx + 1][0])
            omni_voiced = _wall_to_voiced_ms(omni_mid_wall, speech_segs)
            # Only blend if OMNI boundary is reasonably close to syllable estimate (within 22% of voiced span)
            if abs(omni_voiced - vad_voiced) <= max(1600.0, total_voiced_ms * 0.22):
                vad_voiced = 0.55 * omni_voiced + 0.45 * vad_voiced
        target_voiced_bounds.append(vad_voiced)

    # 4. Collect internal pause gaps (>= 180ms) with their exact cumulative voiced position
    internal_gaps: list[tuple[int, int, float, int]] = []
    for gs, ge in pause_gaps:
        if gs > active_start + 150 and ge < active_end - 150:
            v_pos = _wall_to_voiced_ms(0.5 * (gs + ge), speech_segs)
            internal_gaps.append((int(gs), int(ge), v_pos, int(ge - gs)))

    # 5. Monotonic greedy/DP pause-gap snapping for internal boundaries
    # Each boundary snaps to the best unused real pause gap within tolerance
    snap_tol_voiced = max(1100.0, min(2600.0, total_voiced_ms * 0.16))
    chosen_bounds: list[tuple[int, int]] = []  # (prev_sentence_end_ms, next_sentence_start_ms)
    last_gap_idx = -1
    last_wall_ms = active_start + 250

    for b_idx, target_v in enumerate(target_voiced_bounds):
        best_gap_i = -1
        best_score = float("inf")
        for gi in range(last_gap_idx + 1, len(internal_gaps)):
            gs, ge, g_v, g_dur = internal_gaps[gi]
            if gs <= last_wall_ms:
                continue
            dist = abs(g_v - target_v)
            if dist > snap_tol_voiced:
                continue
            # Longer breath pauses (>= 350ms) strongly indicate real sentence breaks
            pause_bonus = min(450.0, g_dur * 0.55)
            score = dist - pause_bonus
            if score < best_score:
                best_score = score
                best_gap_i = gi

        if best_gap_i != -1:
            gs, ge, _, _ = internal_gaps[best_gap_i]
            chosen_bounds.append((gs, ge))
            last_gap_idx = best_gap_i
            last_wall_ms = ge + 200
        else:
            wall = max(last_wall_ms, _voiced_to_wall_ms(target_v, speech_segs))
            wall = min(active_end - 250, wall)
            chosen_bounds.append((wall, wall))
            last_wall_ms = wall + 200

    # 6. Assemble aligned sentence intervals
    aligned: list[dict[str, Any]] = []
    for idx, txt in enumerate(texts, start=1):
        s_ms = active_start if idx == 1 else chosen_bounds[idx - 2][1]
        e_ms = active_end if idx == len(texts) else chosen_bounds[idx - 1][0]
        if e_ms < s_ms + 250:
            e_ms = min(duration_ms, s_ms + 250)
        aligned.append(
            {
                "id": idx,
                "start_ms": int(s_ms),
                "end_ms": int(e_ms),
                "start_s": round(s_ms / 1000.0, 2),
                "end_s": round(e_ms / 1000.0, 2),
                "text": txt,
            }
        )
    return aligned


def _select_adaptive_sentence_span(
    selected_ids: list[int],
    sentences: list[dict[str, Any]],
    min_ms: int = 2200,
    max_ms: int = 16000,
) -> list[int]:
    """Ensure contiguous complete sentence IDs with adaptive duration matching the transcript text.

    - Never slices inside a sentence or forces a rigid 10s duration.
    - Expands by a complete adjacent sentence only if the selection is a tiny fragment (< 2.2s).
    - Trims whole sentences from the tail if multi-sentence selection exceeds 16s.
    """
    if not sentences:
        return []
    id_to_idx = {s["id"]: i for i, s in enumerate(sentences)}
    valid = [i for i in selected_ids if i in id_to_idx]
    if not valid:
        return [sentences[0]["id"]]

    # Make contiguous [lo_idx .. hi_idx] so audio and displayed text match 1:1
    lo = min(id_to_idx[i] for i in valid)
    hi = max(id_to_idx[i] for i in valid)

    def span_ms(a: int, b: int) -> int:
        return int(sentences[b]["end_ms"] - sentences[a]["start_ms"])

    # Trim whole sentences from the tail if too long (always keep at least 1 complete sentence)
    while hi > lo and span_ms(lo, hi) > max_ms:
        hi -= 1

    # Gently expand tiny fragments (< 2.2s) by 1 adjacent complete sentence if it stays reasonable
    if span_ms(lo, hi) < min_ms and len(sentences) > 1:
        can_right = hi + 1 < len(sentences) and span_ms(lo, hi + 1) <= max_ms
        can_left = lo - 1 >= 0 and span_ms(lo - 1, hi) <= max_ms
        if can_right and can_left:
            if span_ms(lo, hi + 1) <= span_ms(lo - 1, hi):
                hi += 1
            else:
                lo -= 1
        elif can_right:
            hi += 1
        elif can_left:
            lo -= 1

    return [sentences[i]["id"] for i in range(lo, hi + 1)]


def detect_pre_apology_candidates(sentences: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for s in sentences:
        if s["start_ms"] > 18000 and s["id"] > 2:
            continue
        for pat in PRE_APOLOGY_REGEXES:
            m = re.search(pat, s["text"], flags=re.IGNORECASE)
            if m:
                candidates.append({"sentence_id": s["id"], "phrase": m.group(0).strip(), "text": s["text"]})
                break
    return candidates


def _levenshtein(a: str | list[str], b: str | list[str]) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def check_asr_completeness(
    transcript: str,
    sentences: list[dict[str, Any]],
    acoustics: dict[str, Any],
    asr_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Layer 2: Multi-signal ASR coverage & truncation gate based on active VAD speech duration."""
    clean_text = (transcript or "").strip()
    effective_s = round(max(0.0, float(acoustics.get("effective_speech_ms") or 0) / 1000.0), 1)
    language = detect_speech_language(clean_text) if clean_text else "zh"
    word_count = count_chinese_and_words(clean_text) if clean_text else 0
    eff_rate = (word_count / max(effective_s / 60.0, 0.05)) if word_count > 0 else 0.0
    finish_reason = str((asr_meta or {}).get("finish_reason") or "").lower()

    reasons: list[str] = []
    if finish_reason == "length":
        reasons.append("output_truncated")
    if effective_s >= 3.0 and word_count == 0:
        reasons.append("empty_transcript")
    elif effective_s >= 8.0:
        if language == "en" and eff_rate < 65.0:
            reasons.append("low_word_coverage")
        elif language != "en" and eff_rate < 105.0:
            reasons.append("low_char_coverage")
    if effective_s >= 25.0 and len(sentences) <= 1:
        reasons.append("single_sentence_long_audio")

    return {
        "needs_retry": bool(reasons),
        "reasons": reasons,
        "language": language,
        "word_count": word_count,
        "effective_speech_s": effective_s,
        "effective_rate": round(eff_rate, 1),
        "sentence_count": len(sentences),
        "finish_reason": finish_reason,
    }


def _align_chunked_transcript(
    chunk_results: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge VAD pause-aligned chunk transcripts and anchor sentences inside each chunk's real timeline."""
    merged_texts: list[str] = []
    merged_raw_segs: list[dict[str, Any]] = []
    aligned_sentences: list[dict[str, Any]] = []
    next_id = 1

    for ch in chunk_results:
        ch_text = (ch.get("transcript") or "").strip()
        if not ch_text:
            continue
        merged_texts.append(ch_text)

        ch_start_ms = int(ch["start_ms"])
        ch_end_ms = int(ch["end_ms"])
        ch_dur_ms = max(600, ch_end_ms - ch_start_ms)
        ch_segs = ch.get("segments") or [{"text": ch_text}]
        merged_raw_segs.extend(ch_segs)

        if audio_dsp.detect_audio_format(ch["path"]) == "mp3":
            ch_ac = {
                "duration_ms": ch_dur_ms,
                "speech_segments": [[0, ch_dur_ms]],
                "pause_gaps": [],
                "silence_segments": [],
            }
        else:
            try:
                ch_ac = audio_dsp.analyze_acoustics(ch["path"])
            except Exception:
                ch_ac = {
                    "duration_ms": ch_dur_ms,
                    "speech_segments": [[0, ch_dur_ms]],
                    "pause_gaps": [],
                    "silence_segments": [],
                }
        local_aligned = split_and_align_sentences(
            ch_text,
            ch_segs,
            ch_ac,
            timestamp_source="none",
        )
        for seg in local_aligned:
            s_ms = ch_start_ms + int(seg["start_ms"])
            e_ms = min(ch_end_ms, ch_start_ms + int(seg["end_ms"]))
            if e_ms < s_ms + 250:
                e_ms = min(ch_end_ms, s_ms + 250)
            aligned_sentences.append(
                {
                    "id": next_id,
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                    "start_s": round(s_ms / 1000.0, 2),
                    "end_s": round(e_ms / 1000.0, 2),
                    "text": seg["text"],
                }
            )
            next_id += 1

    # Join Chinese without extra spaces; join English chunks with spaces
    if not merged_texts:
        return "", [], []
    is_en = detect_speech_language(" ".join(merged_texts)) == "en"
    full_transcript = (" ".join(merged_texts) if is_en else "".join(merged_texts)).strip()
    return full_transcript, merged_raw_segs, aligned_sentences


def _force_bisect_audio(audio_path: Path, out_dir: Path) -> list[dict[str, Any]]:
    """Defensive fallback when the duration source disagrees with pause splitting.

    If StepFun failed on a long recording, we must never fall back to another
    full-file OMNI upload; a single-chunk split is therefore bisected at the
    real audio midpoint (MP3 frames / WAV PCM, zero re-encode for MP3).
    """
    total_ms = int(audio_dsp.get_audio_duration_ms(audio_path))
    if total_ms <= 2000:
        return [{"path": audio_path, "start_ms": 0, "end_ms": total_ms}]
    mid_ms = total_ms // 2
    ext = ".mp3" if audio_dsp.detect_audio_format(audio_path) == "mp3" else ".wav"
    out_dir.mkdir(parents=True, exist_ok=True)
    chunks: list[dict[str, Any]] = []
    for idx, (s_ms, e_ms) in enumerate(((0, mid_ms), (mid_ms, total_ms))):
        out_path = out_dir / f"forced_chunk_{idx:02d}{ext}"
        audio_dsp.slice_audio_clip(audio_path, s_ms, e_ms, out_path)
        chunks.append({"path": out_path, "start_ms": s_ms, "end_ms": e_ms})
    return chunks


def _guard_degraded_slice_bounds(
    raw_start_ms: int,
    raw_end_ms: int,
    acoustics: dict[str, Any],
    duration_ms: int,
    *,
    role: str,
    max_slice_ms: int = 18000,
) -> tuple[int, int]:
    """Layer 4: Prevent exporting duplicate full-length ~86s clips when ASR collapsed to 1 mega-sentence."""
    span = raw_end_ms - raw_start_ms
    if span <= 25000:
        return raw_start_ms, raw_end_ms

    speech_segs: list[list[int]] = acoustics.get("speech_segments") or []
    active_start = speech_segs[0][0] if speech_segs else raw_start_ms
    active_end = speech_segs[-1][1] if speech_segs else raw_end_ms
    active_span = max(1000, active_end - active_start)
    if active_span <= 25000:
        return active_start, active_end

    target_len = min(max_slice_ms, max(8000, int(active_span * 0.25)))
    if role == "improve":
        win_s = active_start
        win_e = min(active_end, win_s + target_len)
    else:
        # Highlight window targets the middle/later steady portion so it never duplicates improve
        win_s = active_start + max(target_len + 2000, int((active_span - target_len) * 0.55))
        win_e = min(active_end, win_s + target_len)
        if win_e - win_s < 6000:
            win_s = max(active_start, active_end - target_len)
            win_e = active_end
    return int(win_s), int(win_e)


# =========================================================================
# MODULE 1: 30s WARM-UP EVALUATOR (M01 / M24 / M02)
# =========================================================================

def _resolve_acoustics(
    audio_path: Path, precomputed: dict[str, Any] | None
) -> dict[str, Any]:
    """Use client-computed PCM acoustics when valid; else compute pure-Python WAV DSP."""
    if (
        isinstance(precomputed, dict)
        and int(precomputed.get("duration_ms") or 0) >= 200
        and isinstance(precomputed.get("speech_segments"), list)
    ):
        dur_ms = int(precomputed["duration_ms"])
        speech_segs = precomputed.get("speech_segments") or [[0, dur_ms]]
        silence_segs = precomputed.get("silence_segments") or []
        pause_gaps = precomputed.get("pause_gaps") or silence_segs
        return {
            "duration_ms": dur_ms,
            "effective_speech_ms": int(precomputed.get("effective_speech_ms") or dur_ms),
            "first_speech_latency_ms": int(precomputed.get("first_speech_latency_ms") or 0),
            "speech_segments": speech_segs,
            "silence_segments": silence_segs,
            "pause_gaps": pause_gaps,
            "valid_pause_count": int(precomputed.get("valid_pause_count") or 0),
            "valid_pause_ratio": float(precomputed.get("valid_pause_ratio") or 0.0),
            "f0_median_hz": float(precomputed.get("f0_median_hz") or 0.0),
            "f0_iqr_hz": float(precomputed.get("f0_iqr_hz") or 0.0),
            "f0_first_15s_ratio": float(precomputed.get("f0_first_15s_ratio") or 1.0),
            "pitch_variation_level": str(precomputed.get("pitch_variation_level") or "balanced"),
            "rms_cv": float(precomputed.get("rms_cv") or 0.0),
        }
    if audio_dsp.detect_audio_format(audio_path) == "mp3":
        dur_ms = max(200, audio_dsp.get_audio_duration_ms(audio_path))
        return {
            "duration_ms": dur_ms,
            "effective_speech_ms": dur_ms,
            "first_speech_latency_ms": 0,
            "speech_segments": [[0, dur_ms]],
            "silence_segments": [],
            "pause_gaps": [],
            "valid_pause_count": 0,
            "valid_pause_ratio": 0.0,
            "f0_median_hz": 0.0,
            "f0_iqr_hz": 0.0,
            "f0_first_15s_ratio": 1.0,
            "pitch_variation_level": "balanced",
            "rms_cv": 0.0,
        }
    return audio_dsp.analyze_acoustics(audio_path)


async def evaluate_warmup(
    *,
    wav_path: Path,
    warmup_type: str,
    payload: dict[str, Any],
    events: dict[str, Any],
    user_id: str = db.DEFAULT_USER_ID,
    attempt_id: str | None = None,
    precomputed_acoustics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    t_dsp = time.perf_counter()
    acoustics = _resolve_acoustics(wav_path, precomputed_acoustics)
    dsp_ms = int(round((time.perf_counter() - t_dsp) * 1000))
    asr_ms = 0
    duration_s = round(acoustics["duration_ms"] / 1000.0, 1)
    effective_s = round(acoustics["effective_speech_ms"] / 1000.0, 1)

    def _finalize_warmup(
        res_dict: dict[str, Any],
        *,
        asr_meta: dict[str, Any] | None = None,
        newly_unlocked_achievements: list[dict[str, Any]] | None = None,
        all_achievements: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        t_db = time.perf_counter()
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        engine = res_dict.get("asr_engine") or ""
        db.record_analysis_timing(
            task_type="warmup",
            asr_engine=engine,
            audio_duration_s=duration_s,
            total_ms=elapsed_ms,
        )
        xp_award = db.award_warmup_xp(warmup_type, res_dict["score"], user_id=user_id)
        db_ms = int(round((time.perf_counter() - t_db) * 1000))
        meta = asr_meta or {}
        trace_id = obs_log.get_trace_id()
        db.record_analysis_log(
            {
                "trace_id": trace_id,
                "task_type": "warmup",
                "mode_code": warmup_type,
                "user_id": obs_log.short_user_id(user_id),
                "attempt_id": attempt_id,
                "status": "ok",
                "audio_duration_s": duration_s,
                "asr_engine": engine,
                "asr_finish_reason": meta.get("finish_reason"),
                "asr_reasoning_tokens": int(meta.get("reasoning_tokens") or 0),
                "dsp_ms": dsp_ms,
                "asr_ms": asr_ms,
                "db_ms": db_ms,
                "total_ms": elapsed_ms,
                "error_msg": meta.get("diag_line"),
            }
        )
        obs_log.log_event(
            "analysis_done",
            task_type="warmup",
            mode_code=warmup_type,
            user_id=obs_log.short_user_id(user_id),
            attempt_id=attempt_id,
            audio_s=duration_s,
            dsp_ms=dsp_ms,
            asr_ms=asr_ms,
            db_ms=db_ms,
            total_ms=elapsed_ms,
            asr_engine=engine,
            asr_r_tok=int(meta.get("reasoning_tokens") or 0),
        )
        out = {
            **res_dict,
            "trace_id": trace_id,
            "elapsed_ms": elapsed_ms,
            "acoustics": {
                "duration_ms": acoustics["duration_ms"],
                "effective_speech_ms": acoustics["effective_speech_ms"],
                "first_speech_latency_ms": acoustics["first_speech_latency_ms"],
                "speech_segments_count": len(acoustics["speech_segments"]),
                "silence_segments_count": len(acoustics["silence_segments"]),
                "valid_pause_count": acoustics["valid_pause_count"],
                "valid_pause_ratio": acoustics["valid_pause_ratio"],
            },
            "xp_gains": xp_award["xp_gains"],
            "dimension_label": xp_award["dimension_label"],
            "gain": xp_award["gain"],
            "amethyst_reward": xp_award["amethyst_reward"],
            "profile": xp_award["profile"],
            "latency_model": db.get_latency_model(engine),
        }
        if newly_unlocked_achievements is not None:
            out["newly_unlocked_achievements"] = newly_unlocked_achievements
        if all_achievements is not None:
            out["achievements"] = all_achievements
        return out

    if warmup_type == "M24":
        # M24 Land the Phrase: primarily instant VAD-driven pause detection!
        speech_segs = acoustics["speech_segments"]
        silences = acoustics["silence_segments"]
        long_pauses = [s for s in silences if (s[1] - s[0]) >= 650]
        sentence_count = len(payload.get("sentences") or []) or 4

        # Quick verbatim check if OMNI available to confirm 0 filler words
        t_asr = time.perf_counter()
        asr_res = await ai_clients.transcribe_and_listen(
            wav_path,
            context_hint="M24 落地收尾朗读：检测句尾停顿与零填充词",
            need_vocal_diag=False,
        )
        asr_ms = int(round((time.perf_counter() - t_asr) * 1000))
        fillers = detect_fillers(asr_res["transcript"])
        filler_cnt = fillers["filler_words_count"]
        pause_ok = len(long_pauses) >= max(1, min(sentence_count - 1, 2))
        score = min(99, max(68, 76 + len(long_pauses) * 6 - filler_cnt * 5))
        badge = (
            "呼吸节奏稳健！成功用句尾停顿取代了废话"
            if pause_ok and filler_cnt == 0
            else f"落地意识已激活！捕捉到 {len(long_pauses)} 处句尾清晰呼吸停顿"
        )
        return _finalize_warmup({
            "warmup_type": "M24",
            "passed": True,
            "score": score,
            "badge_title": badge,
            "highlight_metric": f"{len(long_pauses)} 次清晰停顿 · 填充词 {filler_cnt} 次",
            "detail": f"有效发声 {effective_s}s，检测到 {len(speech_segs)} 段朗读发声与 {len(long_pauses)} 次句尾呼吸停顿。",
            "transcript": asr_res["transcript"],
            "asr_engine": asr_res["engine"],
            "metrics": {
                "duration_s": duration_s,
                "pause_count": len(long_pauses),
                "filler_count": filler_cnt,
            },
        }, asr_meta=asr_res.get("asr_meta"))

    # M01 & M02 use ASR transcript + acoustic metrics
    t_asr = time.perf_counter()
    asr_res = await ai_clients.transcribe_and_listen(
        wav_path,
        context_hint=f"{warmup_type} 30秒破冰热身",
        need_vocal_diag=False,
    )
    asr_ms = int(round((time.perf_counter() - t_asr) * 1000))
    transcript = asr_res["transcript"]

    if warmup_type == "M01":
        # Compute average reaction latency relative to flashcard show timestamps
        card_times: list[int] = events.get("card_timestamps_ms") or []
        speech_segs = acoustics["speech_segments"]
        latencies: list[int] = []
        for ct in card_times:
            for s_ms, _ in speech_segs:
                if s_ms >= ct - 100 and (s_ms - ct) <= 2400:
                    latencies.append(max(180, s_ms - ct))
                    break
        avg_latency_ms = int(sum(latencies) / len(latencies)) if latencies else max(
            420, min(1450, acoustics["first_speech_latency_ms"] or 760)
        )

        # Check forbidden words from shown cards (case-insensitive for bilingual support)
        cards = payload.get("cards") or []
        transcript_low = transcript.lower()
        forbidden_hits: list[str] = []
        for c in cards[: max(1, len(card_times) or len(cards))]:
            for fw in c.get("forbidden") or []:
                if fw and fw.lower() in transcript_low:
                    forbidden_hits.append(fw)
        forbidden_hits = list(dict.fromkeys(forbidden_hits))
        score = min(98, max(72, 96 - max(0, (avg_latency_ms - 650) // 40) - len(forbidden_hits) * 5))
        badge = (
            f"大脑审查已下线！平均反应 {avg_latency_ms / 1000:.2f}s"
            if not forbidden_hits
            else f"开口势能已点燃！平均反应 {avg_latency_ms / 1000:.2f}s"
        )
        detail = (
            "脱口而出的无关词成功打破思维定式，现在直接带着这股松弛感进入 90 秒实战！"
            if not forbidden_hits
            else f"有 {len(forbidden_hits)} 处习惯性冒出原词（{'、'.join(forbidden_hits[:3])}），这说明大脑审查机制刚被你看见——正好趁热进入实战！"
        )
        return _finalize_warmup({
            "warmup_type": "M01",
            "passed": True,
            "score": score,
            "badge_title": badge,
            "highlight_metric": f"平均反应 {avg_latency_ms}ms · 状态已激活",
            "detail": detail,
            "transcript": transcript,
            "asr_engine": asr_res["engine"],
            "metrics": {
                "duration_s": duration_s,
                "avg_latency_ms": avg_latency_ms,
                "forbidden_hits": forbidden_hits,
            },
        }, asr_meta=asr_res.get("asr_meta"))

    # M02 Tongue Twister Focus (bilingual: Chinese characters + English words)
    target_tokens = _tokenize_for_twister(payload.get("text") or "")
    spoken_tokens = _tokenize_for_twister(transcript)
    speech_segs = acoustics.get("speech_segments") or []
    if speech_segs:
        span_ms = max(0, int(speech_segs[-1][1]) - int(speech_segs[0][0]))
        speech_span_s = round(span_ms / 1000.0, 2) if span_ms > 0 else duration_s
    else:
        speech_span_s = duration_s

    if target_tokens and spoken_tokens:
        reps = max(1, round(len(spoken_tokens) / max(len(target_tokens), 1)))
        expected = target_tokens * reps
        dist = _levenshtein(spoken_tokens, expected)
        accuracy = max(0.55, min(1.0, 1.0 - dist / max(len(expected), 1)))
    else:
        reps = 1
        accuracy = 0.85 if effective_s >= 3.0 else 0.72
    pct = int(round(accuracy * 100))

    newly_unlocked_twister: list[dict[str, Any]] | None = None
    all_ach_after_twister: list[dict[str, Any]] | None = None
    if reps >= 3 and pct >= 99 and speech_span_s > 0:
        db.record_twister_3rep_best(speech_span_s, user_id=user_id)
        newly_unlocked_twister, all_ach_after_twister = db.evaluate_and_unlock_achievements(
            user_id=user_id
        )

    highlight_metric = (
        f"清晰度 {pct}% · 完成 {reps} 遍 · {speech_span_s:.1f}s"
        if reps >= 3
        else f"清晰度 {pct}% · 约完成 {reps} 遍"
    )
    return _finalize_warmup(
        {
            "warmup_type": "M02",
            "passed": True,
            "score": max(75, min(100, pct)),
            "badge_title": f"咬字清晰度 {pct}%，口腔与专注力已激活！",
            "highlight_metric": highlight_metric,
            "detail": f"有效发声 {effective_s}s（连读耗时 {speech_span_s:.1f}s），注意力已成功拉回当下，趁热开启 90 秒实战！",
            "transcript": transcript,
            "asr_engine": asr_res["engine"],
            "metrics": {
                "duration_s": duration_s,
                "speech_span_s": speech_span_s,
                "completion_s": speech_span_s,
                "accuracy_pct": pct,
                "estimated_reps": reps,
            },
        },
        asr_meta=asr_res.get("asr_meta"),
        newly_unlocked_achievements=newly_unlocked_twister,
        all_achievements=all_ach_after_twister,
    )


# =========================================================================
# MODULE 2 + 3: 90s CORE PRACTICE + 60s AI SLICE FEEDBACK PIPELINE
# =========================================================================

PRACTICE_SYSTEM_PROMPT = """你是斯坦福即兴沟通教练 Matt Abrahams 风格的 AI 表达教练「即席 iTALK」。
【核心红线（绝对遵守）】
1. 绝不做“背稿打分”！禁止要求用户像背诵标准答案一样说话，重点奖励结构清晰度、临场自然度、真实感染力与有效停顿。
2. 严禁自己编造音频秒数！必须且只能从输入的 `sentences` 列表中挑选 `sentence_id` 填进 `clips.highlight.sentence_ids` 和 `clips.improve.sentence_ids`。
3. 每次只挑 1 处高光切片（必给，鼓励为主，选取 1~2 个相邻完整句子构成自然语义片段，时长随句子自适应，不截断句子）和 1 处唯一最值得改的优化切片（1~2 个相邻完整句子），并给出可直接开口跟读的“精简改写示范”。
4. 气场红牌（pre_apology_alert）：若用户开场前 15 秒说了“不好意思/没准备好/有点紧张/可能讲不好/瞎说”等预先道歉的话，务必触发红牌并温柔指出原因。
5. 所有点评输出必须使用自然、具体、有鼓励感的中文，严格返回 JSON 对象；若用户使用英文作答，`clips.improve.rewrite_demo` 请使用自然地道的英文给出精简改写逐字稿。

必须严格返回以下 JSON Schema：
{
  "scores": {
    "fluency": 0-100整数,
    "structure": 0-100整数,
    "presence": 0-100整数,
    "vocal_energy": 0-100整数
  },
  "summary_title": "基于用户实际转录文本提炼的核心主题短语（严格不超过10个字，不带模式名、引号和标点，如：AI人机协作做PPT、项目排期汇报；若用户用英文作答则用不超过3个英文词）",
  "overall_summary": "1句有温度、抓重点的总评",
  "pre_apology_alert": {
    "triggered": true或false,
    "sentence_id": 整数或null,
    "phrase": "命中的预先道歉原话或空字符串",
    "feedback": "若触发，给出1句温和有力的纠偏建议；未触发则留空"
  },
  "structure_check": {
    "bluf_first_10s": true或false,
    "covered_parts": ["已覆盖的结构路标"],
    "missing_parts": ["缺失或偏弱的结构路标"],
    "comment": "1~2句具体结构点评"
  },
  "special_mode_check": {
    "passed": true或false,
    "note": "针对当前题型（如M09先热爱后姓名/M10突发词/M19打断复述控场/M06切题/M07框架）的专项评价"
  },
  "clips": {
    "highlight": {
      "sentence_ids": [整数],
      "reason": "为什么这一段表现最棒（具体指出亮点）"
    },
    "improve": {
      "sentence_ids": [整数],
      "issue": "这一段最主要的1个问题（如填充词密集/铺垫过长/预先道歉）",
      "rewrite_demo": "AI 精简改写版示范文本（口语化、自然、适合直接大声跟读）"
    }
  }
}"""


async def evaluate_practice(
    *,
    wav_path: Path,
    practice_type: str,
    payload: dict[str, Any],
    events: dict[str, Any],
    warmup_type: str | None = None,
    warmup_metrics: dict[str, Any] | None = None,
    user_id: str = db.DEFAULT_USER_ID,
    attempt_id: str | None = None,
    precomputed_acoustics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    # 1. Local Acoustic DSP Ground Truth (or client-computed lossless 16kHz PCM DSP for MP3 uploads)
    t_dsp = time.perf_counter()
    acoustics = _resolve_acoustics(wav_path, precomputed_acoustics)
    dsp_ms = int(round((time.perf_counter() - t_dsp) * 1000))
    duration_ms = acoustics["duration_ms"]
    effective_ms = acoustics["effective_speech_ms"]

    # 2. ASRAdapter (StepFun or qwen3.8-omni-flash audio direct + native vocal diag)
    context_hint = f"{practice_type} {payload.get('name', '')}: {payload.get('title', '')}"
    t_asr = time.perf_counter()
    asr_res = await ai_clients.transcribe_and_listen(
        wav_path,
        context_hint=context_hint,
        need_vocal_diag=True,
        duration_hint_s=duration_ms / 1000.0,
    )
    asr_ms = int(round((time.perf_counter() - t_asr) * 1000))
    asr_retry_ms = 0
    transcript = asr_res["transcript"]
    vocal_diag = asr_res.get("vocal_diag") or {}
    asr_meta: dict[str, Any] = dict(asr_res.get("asr_meta") or {})

    # 3. Deterministic Rule Layer: initial sentence alignment + Layer 2 completeness gate
    sentences = split_and_align_sentences(
        transcript,
        asr_res.get("raw_segments") or [],
        acoustics,
        timestamp_source=asr_res.get("timestamp_source") or "none",
    )
    quality = check_asr_completeness(transcript, sentences, acoustics, asr_meta)
    if (
        asr_meta.get("skip_full_omni")
        and not str(transcript or "").strip()
        and not quality["needs_retry"]
    ):
        # StepFun failed on a long recording: never accept a silent empty
        # transcript without trying the pause-aligned chunked rescue, even if
        # VAD reports very short effective speech.
        quality["needs_retry"] = True
        quality["reasons"].append("stepfun_failed_empty_transcript")
    asr_meta["initial_check"] = quality
    asr_meta["retried"] = False
    asr_meta["retry_mode"] = None
    asr_meta["chunks_count"] = 1

    # Layer 3: Pause-aligned concurrent chunked retry when initial transcript is truncated or abnormally sparse
    if quality["needs_retry"] and not asr_meta.get("used_dedicated_asr"):
        t_retry = time.perf_counter()
        asr_meta["retried"] = True
        with tempfile.TemporaryDirectory(prefix="italk_asr_retry_") as retry_td:
            chunks = audio_dsp.split_wav_on_pauses(
                wav_path,
                Path(retry_td),
                target_chunk_s=25.0,
                min_chunk_s=12.0,
                max_chunk_s=34.0,
                acoustics=acoustics,
            )
            if asr_meta.get("skip_full_omni") and len(chunks) <= 1 and duration_ms > 4000:
                # Never let a duration-source mismatch turn the long-audio
                # fallback back into a full-file OMNI upload.
                chunks = _force_bisect_audio(wav_path, Path(retry_td))
            asr_meta["chunks_count"] = len(chunks)
            if len(chunks) > 1:
                asr_meta["retry_mode"] = "chunked_omni"
                chunk_results = await ai_clients.transcribe_wav_chunked_omni(
                    chunks,
                    context_hint=context_hint,
                    max_concurrency=3,
                )
                failed_chunks = [
                    f"#{idx + 1} {c.get('error_type') or 'error'} {int(c.get('latency_ms') or 0)}ms"
                    for idx, c in enumerate(chunk_results)
                    if c.get("finish_reason") == "error" or c.get("error")
                ]
                asr_meta["retry_chunks_count"] = len(chunk_results)
                asr_meta["retry_failed_chunks"] = failed_chunks[:4]
                if failed_chunks:
                    prior_diag = str(asr_meta.get("diag_line") or "")
                    suffix = " | 分片失败:" + ", ".join(failed_chunks[:4])
                    asr_meta["diag_line"] = (prior_diag + suffix)[:480]
                r_transcript, _r_raw, r_sentences = _align_chunked_transcript(chunk_results)
                chunk_finishes = [str(c.get("finish_reason") or "") for c in chunk_results]
                retry_finish = "length" if "length" in chunk_finishes else (chunk_finishes[0] if chunk_finishes else "")
            else:
                asr_meta["retry_mode"] = "single_pure_omni"
                retry_one = await ai_clients.transcribe_chunk_omni(
                    wav_path,
                    context_hint=context_hint,
                    chunk_index=1,
                    chunk_total=1,
                    max_tokens=3072,
                )
                r_transcript = (retry_one.get("transcript") or "").strip()
                r_raw_segs = retry_one.get("segments") or []
                r_sentences = split_and_align_sentences(
                    r_transcript,
                    r_raw_segs,
                    acoustics,
                    timestamp_source="none",
                )
                retry_finish = str(retry_one.get("finish_reason") or "")

            r_word_count = count_chinese_and_words(r_transcript) if r_transcript else 0
            orig_word_count = quality["word_count"]
            asr_meta["retry_word_count"] = r_word_count
            asr_meta["retry_finish_reason"] = retry_finish

            # Keep strictly richer result so retry can never degrade transcription quality
            if r_word_count > orig_word_count and r_sentences:
                transcript = r_transcript
                sentences = r_sentences
                asr_meta["retry_accepted"] = True
                asr_res["engine"] = f"{asr_res['engine']} + retry:{asr_meta['retry_mode']}"
                quality = check_asr_completeness(
                    transcript,
                    sentences,
                    acoustics,
                    {"finish_reason": retry_finish},
                )
            else:
                asr_meta["retry_accepted"] = False
        asr_retry_ms = int(round((time.perf_counter() - t_retry) * 1000))

    asr_quality_warning = bool(quality["needs_retry"])
    asr_quality_reasons = list(quality["reasons"])

    language = detect_speech_language(transcript)
    word_count = count_chinese_and_words(transcript)
    eff_minutes = max(effective_ms / 60000.0, duration_ms / 60000.0 * 0.6, 0.08)
    speech_rate_cpm = int(round(word_count / eff_minutes)) if word_count > 0 else 0
    speech_rate_unit = "词/分(WPM)" if language == "en" else "字/分"
    fillers = detect_fillers(transcript)
    pre_apology_candidates = detect_pre_apology_candidates(sentences)

    # Compute deterministic baseline fluency & vocal scores to anchor LLM
    rule_fluency = int(
        max(
            45,
            min(
                96,
                92 - fillers["filler_words_count"] * 4 - (6 if acoustics["valid_pause_ratio"] < 0.03 else 0)
                + (4 if 0.05 <= acoustics["valid_pause_ratio"] <= 0.22 else 0),
            ),
        )
    )
    if language == "en":
        # Ideal natural English spontaneous speaking rate: 125~175 WPM
        rate_penalty = 0 if 115 <= speech_rate_cpm <= 185 else (6 if 100 <= speech_rate_cpm <= 225 else (10 if speech_rate_cpm > 0 else 15))
    else:
        # Ideal natural Chinese speaking rate: 165~255 CPM
        rate_penalty = 0 if 165 <= speech_rate_cpm <= 255 else (8 if speech_rate_cpm > 0 else 15)
    pitch_bonus = 6 if acoustics["pitch_variation_level"] == "balanced" else (-5 if acoustics["pitch_variation_level"] == "flat" else -3)
    dsp_vocal_score = 84 - rate_penalty + pitch_bonus
    raw_omni_tone = vocal_diag.get("tone_energy_score")
    if raw_omni_tone is not None:
        omni_tone_score = int(raw_omni_tone)
        rule_vocal = int(max(50, min(96, round(0.55 * omni_tone_score + 0.45 * dsp_vocal_score))))
    else:
        rule_vocal = int(max(50, min(96, round(dsp_vocal_score))))

    acoustic_summary = {
        "language": language,
        "duration_s": round(duration_ms / 1000.0, 1),
        "effective_speech_s": round(effective_ms / 1000.0, 1),
        "word_count": word_count,
        "speech_rate_cpm": speech_rate_cpm,
        "speech_rate_unit": speech_rate_unit,
        "valid_pause_count": acoustics["valid_pause_count"],
        "valid_pause_ratio": acoustics["valid_pause_ratio"],
        "f0_median_hz": acoustics["f0_median_hz"],
        "f0_iqr_hz": acoustics["f0_iqr_hz"],
        "pitch_variation_level": acoustics["pitch_variation_level"],
        "rms_cv": acoustics["rms_cv"],
        "filler_words_count": fillers["filler_words_count"],
        "filler_details": fillers["filler_details"],
        "asr_engine": asr_res["engine"],
        "asr_quality_warning": asr_quality_warning,
        "asr_quality_reasons": asr_quality_reasons,
        "omni_vocal_diag": vocal_diag,
    }

    # 4. Call TEXT LLM (deepseek-v4.1-flash) for structured rubric evaluation
    user_payload = {
        "practice_type": practice_type,
        "mode_name": payload.get("name"),
        "framework": payload.get("framework"),
        "title": payload.get("title"),
        "prompt": payload.get("prompt"),
        "roadsigns": payload.get("roadsigns"),
        "special_events": {
            "inject_word": payload.get("inject_word"),
            "interrupt_text": payload.get("interrupt_text"),
            **events,
        },
        "rules_check": {
            "filler_words_count": fillers["filler_words_count"],
            "filler_details": fillers["filler_details"],
            "pre_apology_candidates": pre_apology_candidates,
            "baseline_fluency_score": rule_fluency,
            "baseline_vocal_score": rule_vocal,
        },
        "acoustic_metrics": {
            "duration_s": acoustic_summary["duration_s"],
            "speech_rate_cpm": speech_rate_cpm,
            "valid_pause_ratio": acoustics["valid_pause_ratio"],
            "pitch_variation_level": acoustics["pitch_variation_level"],
            "omni_vocal_diag": vocal_diag,
        },
        "sentences": [
            {"id": s["id"], "start_s": s["start_s"], "end_s": s["end_s"], "text": s["text"]}
            for s in sentences
        ],
    }

    ai_feedback: dict[str, Any]
    text_engine = "deepseek-v4.1-flash"
    text_reasoning_tokens = 0
    t_text = time.perf_counter()
    obs_log.pop_last_model_meta()
    try:
        ai_feedback = await ai_clients.chat_text_json(
            system_prompt=PRACTICE_SYSTEM_PROMPT,
            user_payload=user_payload,
            max_tokens=2200,
        )
        t_meta = obs_log.pop_last_model_meta()
        text_reasoning_tokens = int(t_meta.get("reasoning_tokens") or 0)
    except Exception as exc:
        text_engine = f"rule-fallback ({str(exc)[:80]})"
        ai_feedback = _fallback_feedback(
            sentences=sentences,
            rule_fluency=rule_fluency,
            rule_vocal=rule_vocal,
            pre_apology_candidates=pre_apology_candidates,
            fillers=fillers,
            payload=payload,
        )
    text_ms = int(round((time.perf_counter() - t_text) * 1000))

    # Normalize & guard AI feedback fields
    ai_feedback["summary_title"] = _normalize_summary_title(
        ai_feedback.get("summary_title"),
        transcript=transcript,
        prompt_payload=payload,
    )
    scores = ai_feedback.setdefault("scores", {})
    scores["fluency"] = _clamp_score(scores.get("fluency"), rule_fluency)
    scores["structure"] = _clamp_score(scores.get("structure"), 74)
    scores["presence"] = _clamp_score(
        scores.get("presence"), 62 if pre_apology_candidates else 84
    )
    scores["vocal_energy"] = _clamp_score(scores.get("vocal_energy"), rule_vocal)

    pre_alert = ai_feedback.setdefault("pre_apology_alert", {})
    if pre_apology_candidates and not pre_alert.get("triggered"):
        # Ensure rule-matched obvious pre-apology is surfaced if LLM missed it
        first_cand = pre_apology_candidates[0]
        pre_alert["triggered"] = True
        pre_alert["sentence_id"] = first_cand["sentence_id"]
        pre_alert["phrase"] = first_cand["phrase"]
        pre_alert["feedback"] = pre_alert.get("feedback") or (
            f"开场出现“{first_cand['phrase']}”属于预先道歉，容易引导听众放大失误，建议直接用结论开局。"
        )
        scores["presence"] = min(scores["presence"], 68)

    ai_feedback["model_meta"] = {
        "asr_engine": asr_res["engine"],
        "text_engine": text_engine,
        "omni_vocal_diag": vocal_diag,
    }

    # 5. Map LLM sentence_ids -> adaptive complete-sentence span -> VAD pause snapping -> pure-Python WAV slices
    valid_ids = {s["id"]: s for s in sentences}
    id_to_idx = {s["id"]: i for i, s in enumerate(sentences)}
    clips = ai_feedback.setdefault("clips", {})
    hi_obj = clips.setdefault("highlight", {})
    imp_obj = clips.setdefault("improve", {})

    raw_hi_ids = [i for i in (hi_obj.get("sentence_ids") or []) if i in valid_ids]
    if not raw_hi_ids:
        raw_hi_ids = [sentences[-1]["id"]] if len(sentences) > 1 else [sentences[0]["id"]]
    raw_imp_ids = [i for i in (imp_obj.get("sentence_ids") or []) if i in valid_ids]
    if not raw_imp_ids:
        raw_imp_ids = [sentences[0]["id"]]
    if raw_imp_ids == raw_hi_ids and len(sentences) > 1:
        raw_imp_ids = [sentences[0]["id"]] if raw_hi_ids[0] != sentences[0]["id"] else [sentences[-1]["id"]]

    hi_ids = _select_adaptive_sentence_span(raw_hi_ids, sentences)
    imp_ids = _select_adaptive_sentence_span(raw_imp_ids, sentences)

    def _neighbor_guards(span_ids: list[int]) -> tuple[int | None, int | None]:
        lo_i = id_to_idx[span_ids[0]]
        hi_i = id_to_idx[span_ids[-1]]
        prev_end = sentences[lo_i - 1]["end_ms"] if lo_i > 0 else None
        next_start = sentences[hi_i + 1]["start_ms"] if hi_i + 1 < len(sentences) else None
        return prev_end, next_start

    hi_raw_start = min(valid_ids[i]["start_ms"] for i in hi_ids)
    hi_raw_end = max(valid_ids[i]["end_ms"] for i in hi_ids)
    imp_raw_start = min(valid_ids[i]["start_ms"] for i in imp_ids)
    imp_raw_end = max(valid_ids[i]["end_ms"] for i in imp_ids)

    # Layer 4: Hard guardrail so a degraded single-sentence transcript (or runaway span > 35s)
    # never outputs duplicate full-length ~86s clips
    hi_guarded = (hi_raw_end - hi_raw_start) > 25000 and (
        len(sentences) <= 1 or asr_quality_warning or (hi_raw_end - hi_raw_start) > 35000
    )
    imp_guarded = (imp_raw_end - imp_raw_start) > 25000 and (
        len(sentences) <= 1 or asr_quality_warning or (imp_raw_end - imp_raw_start) > 35000
    )
    if hi_guarded:
        hi_raw_start, hi_raw_end = _guard_degraded_slice_bounds(
            hi_raw_start, hi_raw_end, acoustics, duration_ms, role="highlight"
        )
    if imp_guarded:
        imp_raw_start, imp_raw_end = _guard_degraded_slice_bounds(
            imp_raw_start, imp_raw_end, acoustics, duration_ms, role="improve"
        )

    snap_silences = acoustics.get("pause_gaps") or acoustics["silence_segments"]
    hi_prev_end, hi_next_start = (None, None) if hi_guarded else _neighbor_guards(hi_ids)
    imp_prev_end, imp_next_start = (None, None) if imp_guarded else _neighbor_guards(imp_ids)

    hi_s, hi_e = audio_dsp.snap_clip_bounds(
        hi_raw_start,
        hi_raw_end,
        snap_silences,
        duration_ms,
        prev_end_ms=hi_prev_end,
        next_start_ms=hi_next_start,
    )
    imp_s, imp_e = audio_dsp.snap_clip_bounds(
        imp_raw_start,
        imp_raw_end,
        snap_silences,
        duration_ms,
        prev_end_ms=imp_prev_end,
        next_start_ms=imp_next_start,
    )

    t_clip = time.perf_counter()
    clip_uid = uuid.uuid4().hex[:10]
    clip_ext = ".mp3" if audio_dsp.detect_audio_format(wav_path) == "mp3" else ".wav"
    hi_filename = f"hi_{clip_uid}{clip_ext}"
    imp_filename = f"imp_{clip_uid}{clip_ext}"
    hi_url: str | None = None
    imp_url: str | None = None
    tmp_dir = wav_path.parent
    try:
        tmp_hi = tmp_dir / hi_filename
        audio_dsp.slice_audio_clip(wav_path, hi_s, hi_e, tmp_hi)
        hi_url = storage.save_clip(hi_filename, tmp_hi.read_bytes())
    except Exception as exc:
        obs_log.log_event("clip_save_failed", level="warning", role="highlight", error=str(exc)[:180])
        hi_url = None
    try:
        tmp_imp = tmp_dir / imp_filename
        audio_dsp.slice_audio_clip(wav_path, imp_s, imp_e, tmp_imp)
        imp_url = storage.save_clip(imp_filename, tmp_imp.read_bytes())
    except Exception as exc:
        obs_log.log_event("clip_save_failed", level="warning", role="improve", error=str(exc)[:180])
        imp_url = None
    clip_ms = int(round((time.perf_counter() - t_clip) * 1000))

    hi_obj["sentence_ids"] = hi_ids
    hi_obj["start_ms"] = hi_s
    hi_obj["end_ms"] = hi_e
    hi_obj["duration_s"] = round((hi_e - hi_s) / 1000.0, 1)
    hi_obj["text"] = " ".join(valid_ids[i]["text"] for i in hi_ids) if language == "en" else "".join(valid_ids[i]["text"] for i in hi_ids)
    hi_obj["clip_url"] = hi_url

    imp_obj["sentence_ids"] = imp_ids
    imp_obj["start_ms"] = imp_s
    imp_obj["end_ms"] = imp_e
    imp_obj["duration_s"] = round((imp_e - imp_s) / 1000.0, 1)
    imp_obj["text"] = " ".join(valid_ids[i]["text"] for i in imp_ids) if language == "en" else "".join(valid_ids[i]["text"] for i in imp_ids)
    imp_obj["clip_url"] = imp_url

    # 6. Persist session & update Streak + 3D Ability XP (raw 90s upload will be deleted by caller!)
    t_db = time.perf_counter()
    saved = db.save_practice_session(
        practice_type=practice_type,
        prompt_payload=payload,
        transcript_segments=sentences,
        acoustic_summary=acoustic_summary,
        ai_feedback=ai_feedback,
        highlight_clip_url=hi_url,
        improve_clip_url=imp_url,
        warmup_type=warmup_type,
        warmup_metrics=warmup_metrics,
        user_id=user_id,
    )

    elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
    db.record_analysis_timing(
        task_type="practice",
        asr_engine=asr_res["engine"],
        audio_duration_s=acoustic_summary["duration_s"],
        total_ms=elapsed_ms,
    )
    db_ms = int(round((time.perf_counter() - t_db) * 1000))
    trace_id = obs_log.get_trace_id()
    db.record_analysis_log(
        {
            "trace_id": trace_id,
            "task_type": "practice",
            "mode_code": practice_type,
            "user_id": obs_log.short_user_id(user_id),
            "attempt_id": attempt_id,
            "status": "ok",
            "audio_duration_s": acoustic_summary["duration_s"],
            "asr_engine": asr_res["engine"],
            "asr_retried": bool(asr_meta.get("retried")),
            "asr_retry_mode": asr_meta.get("retry_mode"),
            "asr_finish_reason": asr_meta.get("finish_reason"),
            "asr_reasoning_tokens": int(asr_meta.get("reasoning_tokens") or 0),
            "text_reasoning_tokens": text_reasoning_tokens,
            "dsp_ms": dsp_ms,
            "asr_ms": asr_ms,
            "asr_retry_ms": asr_retry_ms,
            "text_ms": text_ms,
            "clip_ms": clip_ms,
            "db_ms": db_ms,
            "total_ms": elapsed_ms,
            "error_msg": asr_meta.get("diag_line"),
        }
    )
    obs_log.log_event(
        "analysis_done",
        task_type="practice",
        mode_code=practice_type,
        user_id=obs_log.short_user_id(user_id),
        attempt_id=attempt_id,
        audio_s=acoustic_summary["duration_s"],
        dsp_ms=dsp_ms,
        asr_ms=asr_ms,
        asr_retry_ms=asr_retry_ms,
        text_ms=text_ms,
        clip_ms=clip_ms,
        db_ms=db_ms,
        total_ms=elapsed_ms,
        asr_retried=bool(asr_meta.get("retried")),
        asr_retry_mode=asr_meta.get("retry_mode"),
        asr_r_tok=int(asr_meta.get("reasoning_tokens") or 0),
        text_r_tok=text_reasoning_tokens,
        asr_engine=asr_res["engine"],
    )

    return {
        "session_id": saved["session_id"],
        "trace_id": trace_id,
        "practice_type": practice_type,
        "transcript": transcript,
        "sentences": sentences,
        "acoustic_summary": acoustic_summary,
        "ai_feedback": ai_feedback,
        "highlight_clip_url": hi_url,
        "improve_clip_url": imp_url,
        "xp_gains": saved["xp_gains"],
        "amethyst_reward": saved["amethyst_reward"],
        "profile": saved["profile"],
        "latency_model": db.get_latency_model(asr_res["engine"]),
        "elapsed_ms": elapsed_ms,
        "rule_diagnostics": {
            "timestamp_source": asr_res.get("timestamp_source") or "none",
            "asr_meta": asr_meta,
            "asr_quality_warning": asr_quality_warning,
            "asr_quality_reasons": asr_quality_reasons,
            "pre_apology_candidates": pre_apology_candidates,
            "baseline_fluency": rule_fluency,
            "baseline_vocal": rule_vocal,
            "vad_speech_segments_count": len(acoustics["speech_segments"]),
            "vad_pause_gaps_count": len(acoustics.get("pause_gaps") or []),
            "events_received": events,
        },
    }


def _clamp_score(val: Any, default: int) -> int:
    try:
        return max(30, min(99, int(round(float(val)))))
    except (TypeError, ValueError):
        return default


_SUMMARY_MODE_PREFIX_RE = re.compile(
    r"^(?:随机词盲盒|随机词|结构框架卡快答|结构框架快答|结构框架|先热爱后姓名|先热爱|突发词无缝接入|突发词融入|突发词衔接挑战|突发词|AI\s*挑剔打断控场|AI\s*打断控场对练|打断控场对练|打断控场|盲盒词|跨部门分享)\s*[·・:：\-—\s]+",
    flags=re.IGNORECASE,
)


def _session_transcript_text(session: dict[str, Any]) -> str:
    segs = session.get("transcript_segments") or []
    if not isinstance(segs, list):
        return ""
    texts = [str(seg.get("text") or "").strip() for seg in segs if isinstance(seg, dict)]
    joined = "".join(t for t in texts if t)
    if joined and detect_speech_language(joined) == "en":
        return " ".join(t for t in texts if t)
    return joined


def _trim_summary_phrase(text: str, max_chars: int = 10) -> str:
    clean = re.sub(r"[「」『』【】“”‘’\"'《》（）()\[\]]+", "", text or "")
    clean = re.sub(r"^[，。！？；：、,.\-—–·・\s]+|[，。！？；：、,.\-—–·・\s]+$", "", clean)
    clean = re.sub(r"[，。！？；：、,!?;:]+", " ", clean).strip()
    clean = _SUMMARY_MODE_PREFIX_RE.sub("", clean).strip()
    if not clean:
        return ""
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", clean))
    if has_cjk:
        clean = re.sub(r"\s+", "", clean)
        if len(clean) > max_chars:
            clean = clean[:max_chars]
        return clean
    words = clean.split()
    if len(words) > 3:
        clean = " ".join(words[:3])
    if len(clean) > 18:
        trimmed = clean[:18]
        if " " in trimmed:
            trimmed = trimmed.rsplit(" ", 1)[0]
        clean = trimmed.strip()
    return clean


def _fallback_summary_title(
    transcript: str = "",
    prompt_payload: dict[str, Any] | None = None,
    max_chars: int = 10,
) -> str:
    raw = (transcript or "").strip()
    if raw:
        raw = re.sub(
            r"^(?:不好意思|对不起|抱歉|我有点紧张|有点紧张|没准备好|先说(?:核心)?结论|结论是|我觉得|其实|那个|然后|就是说?|嗯+|呃+|sorry|um|uh|well)[，。！？；：、,\s]*",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        raw = re.sub(
            r"^(?:不好意思|对不起|抱歉|我有点紧张|有点紧张|没准备好|先说(?:核心)?结论|那个|其实|然后|就是说?|嗯+|呃+)[，。！？；：、,\s]*",
            "",
            raw,
            flags=re.IGNORECASE,
        )
        first_clause = re.split(r"[，。！？；\n,.!?;]", raw, maxsplit=1)[0].strip()
        cand = _trim_summary_phrase(first_clause, max_chars=max_chars)
        if len(cand) >= 3:
            return cand
    title = str((prompt_payload or {}).get("title") or "").strip()
    if title:
        if "·" in title:
            title = title.split("·")[-1].strip()
        cand = _trim_summary_phrase(title, max_chars=max_chars)
        if cand:
            return cand
    return "即兴表达练习"


def _normalize_summary_title(
    raw_title: Any,
    *,
    transcript: str = "",
    prompt_payload: dict[str, Any] | None = None,
    max_chars: int = 10,
) -> str:
    cand = _trim_summary_phrase(str(raw_title or ""), max_chars=max_chars)
    if cand:
        return cand
    return _fallback_summary_title(transcript=transcript, prompt_payload=prompt_payload, max_chars=max_chars)


async def _ensure_session_summary_titles(sessions: list[dict[str, Any]]) -> None:
    """Lazy one-time AI backfill for legacy history sessions missing ai_feedback.summary_title."""
    missing: list[dict[str, Any]] = []
    batch_items: dict[str, str] = {}
    for s in sessions:
        fb = s.get("ai_feedback")
        if not isinstance(fb, dict):
            fb = {}
            s["ai_feedback"] = fb
        if str(fb.get("summary_title") or "").strip():
            continue
        missing.append(s)
        transcript = _session_transcript_text(s)
        if count_chinese_and_words(transcript) >= 8:
            batch_items[s["id"]] = transcript[:450]

    if not missing:
        return

    ai_map: dict[str, str] = {}
    if batch_items:
        try:
            res = await ai_clients.chat_text_json(
                system_prompt=(
                    "你是即席沟通教练的标题提炼助手。请根据每条练习的真实转录文本，各自提炼一个简洁准确的中文核心主题短语。\n"
                    "【要求】\n"
                    "1. 每条严格不超过 10 个字（不计标点，不要包含引号、书名号或句号）。\n"
                    "2. 不要包含模式名（如「随机词」「结构框架」「突发词」「打断控场」等），只概括用户实际讲了什么。\n"
                    "3. 若转录文本为纯英文，请用不超过 3 个英文词概括。\n"
                    '严格返回 JSON：{"summaries": {"<session_id>": "<=10字短语"}}'
                ),
                user_payload={"items": batch_items},
                max_tokens=800,
            )
            raw_summaries = res.get("summaries")
            if isinstance(raw_summaries, dict):
                ai_map = {str(k): str(v or "") for k, v in raw_summaries.items()}
        except Exception:
            ai_map = {}

    for s in missing:
        sid = s["id"]
        transcript = _session_transcript_text(s)
        payload = s.get("prompt_payload") if isinstance(s.get("prompt_payload"), dict) else {}
        raw_ai = ai_map.get(sid)
        if raw_ai:
            title = _normalize_summary_title(raw_ai, transcript=transcript, prompt_payload=payload)
            s["ai_feedback"]["summary_title"] = title
            db.update_session_summary_title(sid, title)
        else:
            s["ai_feedback"]["summary_title"] = _fallback_summary_title(
                transcript=transcript,
                prompt_payload=payload,
            )


def _fallback_feedback(
    *,
    sentences: list[dict[str, Any]],
    rule_fluency: int,
    rule_vocal: int,
    pre_apology_candidates: list[dict[str, Any]],
    fillers: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    hi_id = sentences[-1]["id"] if len(sentences) > 1 else sentences[0]["id"]
    imp_id = sentences[0]["id"]
    triggered = bool(pre_apology_candidates)
    joined_text = "".join(str(s.get("text") or "") for s in sentences)
    return {
        "scores": {
            "fluency": rule_fluency,
            "structure": 75,
            "presence": 62 if triggered else 85,
            "vocal_energy": rule_vocal,
        },
        "summary_title": _fallback_summary_title(transcript=joined_text, prompt_payload=payload),
        "overall_summary": "你已经顺利完成即兴开口输出！保持结构路标和句尾停顿，状态会越来越稳。",
        "pre_apology_alert": {
            "triggered": triggered,
            "sentence_id": pre_apology_candidates[0]["sentence_id"] if triggered else None,
            "phrase": pre_apology_candidates[0]["phrase"] if triggered else "",
            "feedback": "开场避免预先道歉，直接用核心结论开局气场更稳。" if triggered else "",
        },
        "structure_check": {
            "bluf_first_10s": not triggered,
            "covered_parts": [r["label"] for r in (payload.get("roadsigns") or [])[:2]],
            "missing_parts": [r["label"] for r in (payload.get("roadsigns") or [])[2:]],
            "comment": "整体表达自然，收尾部分可以更干脆地给出下一步行动建议。",
        },
        "special_mode_check": {
            "passed": True,
            "note": "完成了本轮即兴输出挑战。",
        },
        "clips": {
            "highlight": {
                "sentence_ids": [hi_id],
                "reason": "这段语气连贯、节奏稳健，展现了不错的即兴掌控力。",
            },
            "improve": {
                "sentence_ids": [imp_id],
                "issue": (
                    f"检测到 {fillers['filler_words_count']} 次填充词，可用句尾吐气停顿 1 秒替代。"
                    if fillers["filler_words_count"] > 0
                    else "开场前 10 秒可以更果断地抛出核心结论（BLUF）。"
                ),
                "rewrite_demo": "先说结论：核心目标已经明确，接下来我们聚焦最关键的一步马上推进。",
            },
        },
    }


# =========================================================================
# WEEKLY 5-MINUTE GROWTH REPORT GENERATOR
# =========================================================================

async def build_weekly_report(
    force_refresh: bool = False,
    user_id: str = db.DEFAULT_USER_ID,
) -> dict[str, Any]:
    week_start_str, sessions = db.get_week_sessions(user_id=user_id)
    if not sessions:
        return {
            "week_start": week_start_str,
            "session_count": 0,
            "practiced_days": [],
            "summary_metrics": None,
            "highlight_compare": None,
            "ai_weekly_advice": "本周还没有练习记录。完成首次 3 分钟即兴闭环后，这里会自动生成你的周初 vs 周末切片对比卡！",
            "recent_sessions": [],
            "achievements": db.list_achievements(user_id=user_id),
            "achievement_branches": db.ACHIEVEMENT_BRANCHES,
        }

    cached = None if force_refresh else db.get_cached_weekly_report(week_start_str, user_id=user_id)
    practiced_days = sorted({s["session_date"] for s in sessions})

    first = sessions[0]
    last = sessions[-1]
    f_scores = (first.get("ai_feedback") or {}).get("scores") or {}
    l_scores = (last.get("ai_feedback") or {}).get("scores") or {}
    zero_apology_count = sum(
        1 for s in sessions if not ((s.get("ai_feedback") or {}).get("pre_apology_alert") or {}).get("triggered")
    )

    summary_metrics = {
        "session_count": len(sessions),
        "days_active": len(practiced_days),
        "fluency": {"start": f_scores.get("fluency", 75), "end": l_scores.get("fluency", 75)},
        "structure": {"start": f_scores.get("structure", 75), "end": l_scores.get("structure", 75)},
        "presence": {"start": f_scores.get("presence", 75), "end": l_scores.get("presence", 75)},
        "vocal_energy": {"start": f_scores.get("vocal_energy", 75), "end": l_scores.get("vocal_energy", 75)},
        "zero_pre_apology_sessions": zero_apology_count,
    }

    highlight_compare = {
        "early": {
            "session_id": first["id"],
            "date": first["session_date"],
            "practice_type": first["practice_type"],
            "title": (first.get("prompt_payload") or {}).get("title") or first["practice_type"],
            "clip_url": first.get("highlight_clip_url"),
            "duration_s": ((first.get("ai_feedback") or {}).get("clips") or {}).get("highlight", {}).get("duration_s", 6.0),
        },
        "latest": {
            "session_id": last["id"],
            "date": last["session_date"],
            "practice_type": last["practice_type"],
            "title": (last.get("prompt_payload") or {}).get("title") or last["practice_type"],
            "clip_url": last.get("highlight_clip_url"),
            "duration_s": ((last.get("ai_feedback") or {}).get("clips") or {}).get("highlight", {}).get("duration_s", 6.0),
        },
    }

    if cached and cached.get("summary_metrics", {}).get("session_count") == len(sessions):
        advice = cached["ai_weekly_advice"]
    else:
        reflections = [
            {
                "date": s["session_date"],
                "mode": s["practice_type"],
                "good": s.get("reflection_good"),
                "next_focus": s.get("reflection_next_focus"),
                "scores": (s.get("ai_feedback") or {}).get("scores"),
            }
            for s in sessions[-7:]
        ]
        try:
            res = await ai_clients.chat_text_json(
                system_prompt=(
                    "你是即席沟通教练。根据用户本周的练习得分变化和微自省记录，写出一段简洁温暖、可执行的中文周复盘与下周训练建议（不超过90字）。"
                    '严格返回 JSON：{"ai_weekly_advice": "..."}'
                ),
                user_payload={"summary_metrics": summary_metrics, "reflections": reflections},
                max_tokens=1000,
            )
            advice = (res.get("ai_weekly_advice") or "").strip() or _default_weekly_advice(summary_metrics)
        except Exception:
            advice = _default_weekly_advice(summary_metrics)

        db.upsert_weekly_report(
            week_start=week_start_str,
            summary_metrics=summary_metrics,
            highlight_compare=highlight_compare,
            ai_weekly_advice=advice,
            user_id=user_id,
        )

    recent_sessions = list(reversed(sessions[-10:]))
    await _ensure_session_summary_titles(recent_sessions)

    return {
        "week_start": week_start_str,
        "session_count": len(sessions),
        "practiced_days": practiced_days,
        "summary_metrics": summary_metrics,
        "highlight_compare": highlight_compare,
        "ai_weekly_advice": advice,
        "recent_sessions": recent_sessions,
        "achievements": db.list_achievements(user_id=user_id),
        "achievement_branches": db.ACHIEVEMENT_BRANCHES,
    }


def _default_weekly_advice(summary: dict[str, Any]) -> str:
    return (
        f"本周已完成 {summary['session_count']} 次即兴练习，其中 {summary['zero_pre_apology_sessions']} 场达成零预先道歉！"
        "下周建议继续用「句尾吐气停顿 1 秒」巩固流畅度，并多挑战 1 次「打断控场对练」。"
    )
