"""Model API adapters bound directly to root model_selection.py + .env.

- [ASR ] StepFun stepaudio-2.5-asr (when ASR_API_KEY is configured)
- [OMNI] qwen3.8-omni-flash (active multimodal verbatim ASR fallback + native vocal/tone diagnostic)
- [TEXT] deepseek-v4.1-flash (JSON-mode structure, presence, slice-ID & rewrite evaluation)
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
import time
import wave
import weakref
from pathlib import Path
from typing import Any

import httpx

from . import obs_log

# Import root model_selection.py cleanly as the single source of truth
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import model_selection as ms  # noqa: E402

_ASYNC_CLIENTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = (
    weakref.WeakKeyDictionary()
)


def _get_async_client() -> httpx.AsyncClient:
    """Return a keep-alive AsyncClient scoped to the current event loop."""
    loop = asyncio.get_running_loop()
    client = _ASYNC_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=45.0,
            limits=httpx.Limits(max_keepalive_connections=12, max_connections=24),
        )
        _ASYNC_CLIENTS[loop] = client
    return client


def _thinking_off_enabled() -> bool:
    """Disable model reasoning chain by default (verified 2x-4.7x faster on openclaw)."""
    return os.getenv("ITALK_LLM_THINKING_OFF", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _apply_thinking_policy(body: dict[str, Any]) -> dict[str, Any]:
    if _thinking_off_enabled():
        body["thinking"] = {"type": "disabled"}
    return body


def _omni_vocal_diag_with_stepfun() -> bool:
    """When StepFun ASR is active, skip slow OMNI audio upload unless explicitly enabled."""
    return os.getenv("ITALK_OMNI_VOCAL_DIAG", "0").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def resolve_asr_engine() -> str:
    """Return active ASR engine key: 'stepfun' or 'omni'."""
    override: str | None = None
    try:
        from . import db

        override = db.get_asr_engine_override()
    except Exception:
        override = None
    if override == "omni":
        return "omni"
    if override == "stepfun":
        return "stepfun" if ms.asr.api_key else "omni"
    return "stepfun" if ms.asr.api_key else "omni"


def get_asr_switch_status() -> dict[str, Any]:
    """Return key-free ASR switch metadata for /admin."""
    override: str | None = None
    try:
        from . import db

        override = db.get_asr_engine_override()
    except Exception:
        override = None
    selected = resolve_asr_engine()
    return {
        "selected_engine": selected,
        "configured_override": override,
        "stepfun_configured": bool(ms.asr.api_key),
        "omni_configured": bool(ms.omni.api_key),
        "stepfun_model": ms.asr.model,
        "omni_model": ms.omni.model,
        "active_engine": ms.asr.model if selected == "stepfun" else ms.omni.model,
        "omni_vocal_diag_with_stepfun": _omni_vocal_diag_with_stepfun(),
    }


def get_model_status() -> dict[str, Any]:
    """Return safe, key-free runtime model availability for /api/health."""
    asr_ready = bool(ms.asr.api_key)
    omni_ready = bool(ms.omni.api_key)
    text_ready = bool(ms.text.api_key)
    selected = resolve_asr_engine()
    return {
        "asr": {
            "model": ms.asr.model,
            "configured": asr_ready,
            "selected_engine": selected,
            "active_engine": (
                ms.asr.model
                if selected == "stepfun"
                else f"{ms.omni.model} (OMNI Audio Fallback)"
            ),
        },
        "omni": {
            "model": ms.omni.model,
            "configured": omni_ready,
        },
        "text": {
            "model": ms.text.model,
            "configured": text_ready,
        },
        "thinking_off": _thinking_off_enabled(),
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
    except Exception as exc:
        obs_log.log_event("usage_record_failed", level="warning", engine=engine, error=str(exc)[:160])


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
    thinking_off = _thinking_off_enabled()
    effective_max_tokens = min(max_tokens, 1600) if thinking_off else max_tokens
    body = _apply_thinking_policy(
        {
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
            "max_tokens": effective_max_tokens,
        }
    )
    t0 = time.perf_counter()
    try:
        resp = await _get_async_client().post(
            f"{ms.omni.base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {ms.omni.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=40.0,
        )
        resp.raise_for_status()
        res_json = resp.json()
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        choice = res_json["choices"][0]
        finish_reason = str(choice.get("finish_reason") or "")
        usage = res_json.get("usage") or {}
        r_tokens = obs_log.extract_reasoning_tokens(usage)
        _record_usage_safe(ms.omni.model, usage)
        content = choice["message"].get("content") or ""
        parsed = _extract_json_object(content)
        transcript = (parsed.get("transcript") or "").strip()
        segments = _normalize_segment_texts(parsed)
        if not segments and transcript:
            segments = [{"text": transcript}]
        obs_log.log_event(
            "llm_call",
            stage="omni_chunk",
            model=ms.omni.model,
            chunk=f"{chunk_index}/{chunk_total}",
            audio_s=wav_dur_s,
            elapsed_ms=elapsed_ms,
            thinking_off=thinking_off,
            finish_reason=finish_reason,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            reasoning_tokens=r_tokens,
        )
        return {
            "transcript": transcript,
            "segments": segments,
            "finish_reason": finish_reason,
            "usage": usage,
            "reasoning_tokens": r_tokens,
            "latency_ms": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        obs_log.log_event(
            "llm_call_error",
            level="error",
            stage="omni_chunk",
            model=ms.omni.model,
            chunk=f"{chunk_index}/{chunk_total}",
            audio_s=wav_dur_s,
            elapsed_ms=elapsed_ms,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        return {
            "transcript": "",
            "segments": [],
            "finish_reason": "error",
            "usage": {},
            "reasoning_tokens": 0,
            "latency_ms": elapsed_ms,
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
        "asr_meta": dict,                # finish_reason, usage, reasoning_tokens, latency_ms, used_dedicated_asr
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
        "reasoning_tokens": 0,
        "latency_ms": 0,
    }

    selected_engine = resolve_asr_engine()

    # Path A: Dedicated StepFun ASR when selected AND ASR_API_KEY is configured
    # Official StepAudio 2.5 ASR sync endpoint: POST /v1/audio/transcriptions
    # supports response_format="json"|"text" (NOT "verbose_json") and returns {"text": "..."}.
    if selected_engine == "stepfun" and ms.asr.api_key:
        t0 = time.perf_counter()
        try:
            with wav_path.open("rb") as f:
                files = {"file": (wav_path.name, f, "audio/wav")}
                data = {"model": ms.asr.model, "response_format": "json"}
                headers = {"Authorization": f"Bearer {ms.asr.api_key}"}
                resp = await _get_async_client().post(
                    ms.asr.endpoint, headers=headers, data=data, files=files, timeout=35.0
                )
                resp.raise_for_status()
                payload = resp.json()
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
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
                asr_meta["latency_ms"] = elapsed_ms
                if raw_segments:
                    timestamp_source = "asr"
                _record_usage_safe(ms.asr.model, {"prompt_tokens": 0, "completion_tokens": 0})
                obs_log.log_event(
                    "llm_call",
                    stage="stepfun_asr",
                    model=ms.asr.model,
                    elapsed_ms=elapsed_ms,
                    chars=len(transcript),
                    segments=len(raw_segments),
                )
        except Exception as exc:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            obs_log.log_event(
                "llm_call_error",
                level="warning",
                stage="stepfun_asr",
                model=ms.asr.model,
                elapsed_ms=elapsed_ms,
                error_type=type(exc).__name__,
                error=str(exc)[:200],
            )
            vocal_diag["asr_warning"] = f"StepFun ASR fallback triggered: {exc}"

    # Path B: OMNI multimodal audio
    # - Used as primary ASR when admin selects 'omni' or StepFun fails/unconfigured.
    # - When StepFun succeeded, skip slow OMNI vocal_diag audio upload unless ITALK_OMNI_VOCAL_DIAG=1.
    run_omni_vocal_diag = need_vocal_diag and (
        not asr_meta["used_dedicated_asr"] or _omni_vocal_diag_with_stepfun()
    )
    if ms.omni.api_key and (not transcript or run_omni_vocal_diag):
        audio_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
        data_uri = f"data:audio/wav;base64,{audio_b64}"
        wav_dur_s = _wav_duration_s(wav_path)
        thinking_off = _thinking_off_enabled()

        if not transcript and not need_vocal_diag:
            # Lightweight warmup path: pure verbatim transcription only (zero vocal_diag/segments bloat)
            dur_hint = f"音频总时长约 {wav_dur_s} 秒。" if wav_dur_s > 0 else ""
            prompt = (
                "你是一位严谨的逐字语音转写助手。\n"
                f"请从头到尾逐字原样转写整段音频，不要输出时间戳或点评。{dur_hint}\n"
                "【铁律】绝不要润色或删掉口语填充词！必须如实保留所有“嗯、呃、啊、那个、然后、就是、其实、um、uh、like、you know”以及重复词和卡顿。\n"
                f"练习上下文：{context_hint or '即兴口语热身练习'}\n\n"
                '严格只输出一个 JSON 对象：{"transcript": "完整逐字转写文本（无有效人声填空字符串）"}'
            )
            max_toks = 1500 if thinking_off else 2400
            stage_name = "omni_warmup_asr"
        elif not transcript:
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
                '  }\n'
                "}"
            )
            max_toks = 2400 if thinking_off else 4096
            stage_name = "omni_asr_and_diag"
        else:
            prompt = (
                "你是一位沟通与声音教练。请仅基于这段音频的真实听觉特征，评估说话人的声音活力、语调起伏、情绪真诚度与紧张度。\n"
                f"练习上下文：{context_hint or '即兴口语表达练习'}\n"
                "严格只输出一个 JSON 对象：\n"
                '{"vocal_diag": {"tone_energy_score": 80, "sincerity_note": "1句具体中文听觉点评", "pace_feel": "适中", "pitch_impression": "有起伏"}}'
            )
            max_toks = 600 if thinking_off else 1200
            stage_name = "omni_vocal_diag"

        body = _apply_thinking_policy(
            {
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
        )
        t0 = time.perf_counter()
        try:
            resp = await _get_async_client().post(
                f"{ms.omni.base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {ms.omni.api_key}",
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=45.0,
            )
            resp.raise_for_status()
            res_json = resp.json()
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            choice = res_json["choices"][0]
            finish_reason = str(choice.get("finish_reason") or "")
            usage = res_json.get("usage") or {}
            r_tokens = obs_log.extract_reasoning_tokens(usage)
            _record_usage_safe(ms.omni.model, usage)
            content = choice["message"].get("content") or ""
            if not transcript:
                asr_meta["finish_reason"] = finish_reason
                asr_meta["usage"] = usage
                asr_meta["reasoning_tokens"] = r_tokens
                asr_meta["latency_ms"] = elapsed_ms
            parsed = _extract_json_object(content)
            if not transcript:
                transcript = (parsed.get("transcript") or "").strip()
                raw_segments = _normalize_segment_texts(parsed)
                if not raw_segments and transcript and not need_vocal_diag:
                    raw_segments = [{"text": transcript}]
                engine_used = f"{ms.omni.model} (OMNI Audio)"
            if need_vocal_diag and isinstance(parsed.get("vocal_diag"), dict):
                vocal_diag.update(parsed["vocal_diag"])
            obs_log.log_event(
                "llm_call",
                stage=stage_name,
                model=ms.omni.model,
                audio_s=wav_dur_s,
                elapsed_ms=elapsed_ms,
                thinking_off=thinking_off,
                finish_reason=finish_reason,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                reasoning_tokens=r_tokens,
            )
        except Exception as exc:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            if not transcript:
                asr_meta["finish_reason"] = "error"
                asr_meta["latency_ms"] = elapsed_ms
            vocal_diag["omni_error"] = str(exc)[:200]
            obs_log.log_event(
                "llm_call_error",
                level="error",
                stage=stage_name,
                model=ms.omni.model,
                audio_s=wav_dur_s,
                elapsed_ms=elapsed_ms,
                thinking_off=thinking_off,
                error_type=type(exc).__name__,
                error=str(exc)[:200],
            )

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
    """Call deepseek-v4.1-flash (TEXT) in strict JSON mode with thinking disabled by default."""
    if not ms.text.api_key:
        raise RuntimeError("TEXT_API_KEY 未配置")

    user_content = (
        json.dumps(user_payload, ensure_ascii=False)
        if isinstance(user_payload, dict)
        else str(user_payload)
    )
    thinking_off = _thinking_off_enabled()
    effective_max_tokens = min(max_tokens, 1600) if thinking_off else max_tokens
    body = _apply_thinking_policy(
        {
            "model": ms.text.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": effective_max_tokens,
        }
    )
    t0 = time.perf_counter()
    try:
        resp = await _get_async_client().post(
            f"{ms.text.base_url.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {ms.text.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=30.0,
        )
        resp.raise_for_status()
        res_json = resp.json()
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        usage = res_json.get("usage") or {}
        r_tokens = obs_log.extract_reasoning_tokens(usage)
        _record_usage_safe(ms.text.model, usage)
        choice = res_json["choices"][0]
        finish_reason = str(choice.get("finish_reason") or "")
        obs_log.record_last_model_meta(
            {
                "model": ms.text.model,
                "elapsed_ms": elapsed_ms,
                "finish_reason": finish_reason,
                "reasoning_tokens": r_tokens,
                "usage": usage,
            }
        )
        obs_log.log_event(
            "llm_call",
            stage="text_json",
            model=ms.text.model,
            elapsed_ms=elapsed_ms,
            thinking_off=thinking_off,
            finish_reason=finish_reason,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            reasoning_tokens=r_tokens,
        )
        msg = choice["message"]
        content = msg.get("content") or ""
        return _extract_json_object(content)
    except Exception as exc:
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        obs_log.log_event(
            "llm_call_error",
            level="error",
            stage="text_json",
            model=ms.text.model,
            elapsed_ms=elapsed_ms,
            thinking_off=thinking_off,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        raise
