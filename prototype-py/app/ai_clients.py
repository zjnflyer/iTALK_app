"""Model API adapters bound directly to root model_selection.py + .env.

- [ASR ] StepFun stepaudio-2.5-asr (when ASR_API_KEY is configured)
- [OMNI] qwen3.8-omni-flash (active multimodal verbatim ASR fallback + native vocal/tone diagnostic)
- [TEXT] deepseek-v4.1-flash (JSON-mode structure, presence, slice-ID & rewrite evaluation)
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import sys
import wave
from pathlib import Path
from typing import Any

import httpx

# Import root model_selection.py cleanly as the single source of truth
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import model_selection as ms  # noqa: E402


def get_model_status() -> dict[str, Any]:
    """Return safe, key-free runtime model availability for /api/health."""
    asr_ready = bool(ms.asr.api_key)
    omni_ready = bool(ms.omni.api_key)
    text_ready = bool(ms.text.api_key)
    return {
        "asr": {
            "model": ms.asr.model,
            "configured": asr_ready,
            "active_engine": ms.asr.model if asr_ready else f"{ms.omni.model} (OMNI Audio Fallback)",
        },
        "omni": {
            "model": ms.omni.model,
            "configured": omni_ready,
        },
        "text": {
            "model": ms.text.model,
            "configured": text_ready,
        },
        "missing_keys": ms.missing_keys(),
    }


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly parse JSON from model content (handles markdown code fences if present)."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty model content")
    # Strip markdown ```json ... ``` fences
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Fallback: locate first { ... last }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Could not parse JSON object from content: {text[:160]}")


def _wav_duration_s(wav_path: Path) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            return round(wf.getnframes() / max(wf.getframerate(), 1), 1)
    except Exception:
        return 0.0


def _normalize_segment_texts(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract clean text-only segments from OMNI JSON (ignores hallucinated timestamps)."""
    out: list[dict[str, Any]] = []
    for key in ("segments", "sentences"):
        raw = parsed.get(key)
        if not isinstance(raw, list) or not raw:
            continue
        for item in raw:
            if isinstance(item, dict):
                txt = str(item.get("text") or "").strip()
            else:
                txt = str(item).strip()
            if txt:
                out.append({"text": txt})
        if out:
            break
    return out


def _record_usage_safe(engine: str | None, usage: dict | None) -> None:
    """Best-effort token/call accounting for the local admin dashboard."""
    try:
        if usage:
            from . import db
            db.record_llm_usage(engine, usage)
    except Exception:
        pass


async def transcribe_chunk_omni(
    wav_path: Path,
    *,
    context_hint: str = "",
    chunk_index: int = 1,
    chunk_total: int = 1,
    max_tokens: int = 2400,
) -> dict[str, Any]:
    """Focused pure-verbatim transcription call for a single audio clip/chunk (zero timestamps/vocal diag)."""
    if not ms.omni.api_key:
        return {"transcript": "", "segments": [], "finish_reason": "missing_key", "usage": {}}

    wav_dur_s = _wav_duration_s(wav_path)
    audio_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
    data_uri = f"data:audio/wav;base64,{audio_b64}"
    part_hint = f"这是完整录音的第 {chunk_index}/{chunk_total} 段，" if chunk_total > 1 else ""
    dur_hint = f"时长约 {wav_dur_s} 秒。" if wav_dur_s > 0 else ""

    prompt = (
        "你是一位严谨的逐字语音转写助手。\n"
        f"{part_hint}{dur_hint}请从头到尾完整逐字转写这段音频中的全部人声内容，不要遗漏开头、结尾或任何一句话，也不要输出时间戳。\n"
        "【铁律】绝不要润色或删掉口语填充词！必须如实保留所有“嗯、呃、啊、那个、然后、就是、其实、um、uh、like、you know”以及重复词和卡顿。\n"
        f"练习背景：{context_hint or '即兴口语表达练习'}\n\n"
        "严格只输出一个 JSON 对象：\n"
        "{\n"
        '  "transcript": "完整逐字转写文本（保留填充词与自然标点；无有效人声则填空字符串）",\n'
        '  "segments": ["按自然停顿拆分出的第1句", "第2句"]\n'
        "}"
    )
    body = {
        "model": ms.omni.model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "input_audio", "input_audio": {"data": data_uri, "format": "wav"}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "max_tokens": max_tokens,
    }
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{ms.omni.base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {ms.omni.api_key}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            resp.raise_for_status()
            res_json = resp.json()
            choice = res_json["choices"][0]
            finish_reason = str(choice.get("finish_reason") or "")
            usage = res_json.get("usage") or {}
            _record_usage_safe(ms.omni.model, usage)
            content = choice["message"].get("content") or ""
            parsed = _extract_json_object(content)
            transcript = (parsed.get("transcript") or "").strip()
            segments = _normalize_segment_texts(parsed)
            if not segments and transcript:
                segments = [{"text": transcript}]
            return {
                "transcript": transcript,
                "segments": segments,
                "finish_reason": finish_reason,
                "usage": usage,
            }
    except Exception as exc:
        return {
            "transcript": "",
            "segments": [],
            "finish_reason": "error",
            "usage": {},
            "error": str(exc)[:200],
        }


async def transcribe_wav_chunked_omni(
    chunks: list[dict[str, Any]],
    *,
    context_hint: str = "",
    max_concurrency: int = 3,
) -> list[dict[str, Any]]:
    """Transcribe pause-aligned WAV chunks concurrently via qwen3.8-omni-flash."""
    sem = asyncio.Semaphore(max(1, max_concurrency))
    total = len(chunks)

    async def _run_one(idx: int, ch: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            res = await transcribe_chunk_omni(
                ch["path"],
                context_hint=context_hint,
                chunk_index=idx + 1,
                chunk_total=total,
                max_tokens=2400,
            )
            return {
                "start_ms": int(ch["start_ms"]),
                "end_ms": int(ch["end_ms"]),
                "path": ch["path"],
                **res,
            }

    return await asyncio.gather(*(_run_one(i, ch) for i, ch in enumerate(chunks)))


async def transcribe_and_listen(
    wav_path: Path,
    *,
    context_hint: str = "",
    need_vocal_diag: bool = True,
) -> dict[str, Any]:
    """Dual-path ASR + Native Acoustic Listen Adapter.

    Returns:
      {
        "engine": str,
        "timestamp_source": str,         # "asr" | "none"
        "transcript": str,               # Verbatim transcript preserving filler words
        "raw_segments": list[dict],      # Text segments (with timestamps when dedicated ASR is active)
        "vocal_diag": dict,              # Native OMNI vocal/tone assessment
        "asr_meta": dict,                # finish_reason, usage, used_dedicated_asr
      }
    """
    transcript = ""
    raw_segments: list[dict[str, Any]] = []
    vocal_diag: dict[str, Any] = {}
    engine_used = "fallback"
    timestamp_source = "none"
    asr_meta: dict[str, Any] = {
        "used_dedicated_asr": False,
        "finish_reason": "",
        "usage": {},
    }

    # Path A: Dedicated StepFun ASR when ASR_API_KEY is configured
    if ms.asr.api_key:
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                with wav_path.open("rb") as f:
                    files = {"file": (wav_path.name, f, "audio/wav")}
                    data = {"model": ms.asr.model, "response_format": "verbose_json"}
                    headers = {"Authorization": f"Bearer {ms.asr.api_key}"}
                    resp = await client.post(ms.asr.endpoint, headers=headers, data=data, files=files)
                    resp.raise_for_status()
                    payload = resp.json()
                    transcript = (payload.get("text") or "").strip()
                    for seg in payload.get("segments") or []:
                        raw_segments.append(
                            {
                                "start_s": float(seg.get("start", 0.0)),
                                "end_s": float(seg.get("end", 0.0)),
                                "text": (seg.get("text") or "").strip(),
                            }
                        )
                    engine_used = ms.asr.model
                    asr_meta["used_dedicated_asr"] = True
                    asr_meta["finish_reason"] = "stop"
                    if raw_segments:
                        timestamp_source = "asr"
        except Exception as exc:
            vocal_diag["asr_warning"] = f"StepFun ASR fallback triggered: {exc}"

    # Path B: OMNI multimodal audio (acts as primary ASR fallback when StepFun key is empty,
    # AND provides native vocal/tone/sincerity diagnosis!)
    # Layer 1 optimization: drop hallucinated start_s/end_s estimation from OMNI prompt (local VAD
    # aligns pause boundaries accurately) and raise max_tokens to 4096 so reasoning_content never
    # starves or truncates the verbatim transcript.
    if ms.omni.api_key and (not transcript or need_vocal_diag):
        audio_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
        data_uri = f"data:audio/wav;base64,{audio_b64}"
        wav_dur_s = _wav_duration_s(wav_path)

        if not transcript:
            dur_hint = f"音频总时长为 {wav_dur_s} 秒，请务必从头到尾完整转写，不要遗漏任何一句。" if wav_dur_s > 0 else ""
            prompt = (
                "你是一位严谨的语音转写与口语声学诊断助手。\n"
                f"任务1（最高优先级）：逐字原样转写整段音频，并按自然停顿拆分为完整句子（无需标注时间戳）。{dur_hint}\n"
                "【铁律】绝不要润色或删掉口语填充词！必须如实保留所有“嗯、呃、啊、那个、然后、就是、其实、um、uh”以及重复词和卡顿。\n"
                "任务2：请凭真实听觉，评估说话人的声音活力、语调起伏、情绪真诚度与节奏感。\n"
                f"练习上下文：{context_hint or '即兴口语表达练习'}\n\n"
                "请严格只输出一个 JSON 对象，格式如下：\n"
                "{\n"
                '  "transcript": "完整逐字转写文本（保留所有填充词和标点；如果音频几乎无有效人声，填空字符串）",\n'
                '  "segments": ["按自然停顿拆分出的第1句", "第2句"],\n'
                '  "vocal_diag": {\n'
                '    "tone_energy_score": 78,\n'
                '    "sincerity_note": "用1句具体的中文描述你听到的声音感染力/真诚度/紧张度",\n'
                '    "pace_feel": "偏快/适中/偏慢",\n'
                '    "pitch_impression": "有起伏/略平直/开场偏紧"\n'
                "  }\n"
                "}"
            )
            max_toks = 4096
        else:
            prompt = (
                "你是一位沟通与声音教练。请仅基于这段音频的真实听觉特征，评估说话人的声音活力、语调起伏、情绪真诚度与紧张度。\n"
                f"练习上下文：{context_hint or '即兴口语表达练习'}\n"
                "严格只输出一个 JSON 对象：\n"
                '{"vocal_diag": {"tone_energy_score": 80, "sincerity_note": "1句具体中文听觉点评", "pace_feel": "适中", "pitch_impression": "有起伏"}}'
            )
            max_toks = 1200

        body = {
            "model": ms.omni.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_audio", "input_audio": {"data": data_uri, "format": "wav"}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
            "max_tokens": max_toks,
        }
        try:
            async with httpx.AsyncClient(timeout=65.0) as client:
                resp = await client.post(
                    f"{ms.omni.base_url.rstrip('/')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {ms.omni.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
                resp.raise_for_status()
                res_json = resp.json()
                choice = res_json["choices"][0]
                finish_reason = str(choice.get("finish_reason") or "")
                usage = res_json.get("usage") or {}
                _record_usage_safe(ms.omni.model, usage)
                content = choice["message"].get("content") or ""
                if not transcript:
                    asr_meta["finish_reason"] = finish_reason
                    asr_meta["usage"] = usage
                parsed = _extract_json_object(content)
                if not transcript:
                    transcript = (parsed.get("transcript") or "").strip()
                    raw_segments = _normalize_segment_texts(parsed)
                    engine_used = f"{ms.omni.model} (OMNI Audio)"
                if isinstance(parsed.get("vocal_diag"), dict):
                    vocal_diag.update(parsed["vocal_diag"])
        except Exception as exc:
            if not transcript:
                asr_meta["finish_reason"] = "error"
            vocal_diag["omni_error"] = str(exc)[:200]

    return {
        "engine": engine_used,
        "timestamp_source": timestamp_source,
        "transcript": transcript,
        "raw_segments": raw_segments,
        "vocal_diag": vocal_diag,
        "asr_meta": asr_meta,
    }


async def chat_text_json(
    *,
    system_prompt: str,
    user_payload: dict[str, Any] | str,
    max_tokens: int = 2200,
) -> dict[str, Any]:
    """Call deepseek-v4.1-flash (TEXT) in strict JSON mode with generous reasoning token budget."""
    if not ms.text.api_key:
        raise RuntimeError("TEXT_API_KEY 未配置")

    user_content = (
        json.dumps(user_payload, ensure_ascii=False)
        if isinstance(user_payload, dict)
        else str(user_payload)
    )
    body = {
        "model": ms.text.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{ms.text.base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {ms.text.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
        )
        resp.raise_for_status()
        res_json = resp.json()
        _record_usage_safe(ms.text.model, res_json.get("usage") or {})
        msg = res_json["choices"][0]["message"]
        content = msg.get("content") or ""
        return _extract_json_object(content)
