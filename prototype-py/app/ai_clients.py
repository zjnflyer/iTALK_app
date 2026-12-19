"""Model API adapters bound directly to root model_selection.py + .env.

- [ASR ] StepFun stepaudio-2.5-asr (when ASR_API_KEY is configured)
- [OMNI] qwen3.8-omni-flash (active multimodal verbatim ASR fallback + native vocal/tone diagnostic)
- [TEXT] deepseek-v4.1-flash (JSON-mode structure, presence, slice-ID & rewrite evaluation)
"""

from __future__ import annotations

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
        "transcript": str,               # Verbatim transcript preserving filler words
        "raw_segments": list[dict],      # Optional [{start_s, end_s, text}]
        "vocal_diag": dict,              # Native OMNI vocal/tone assessment
      }
    """
    transcript = ""
    raw_segments: list[dict[str, Any]] = []
    vocal_diag: dict[str, Any] = {}
    engine_used = "fallback"
    timestamp_source = "none"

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
                    if raw_segments:
                        timestamp_source = "asr"
        except Exception as exc:
            vocal_diag["asr_warning"] = f"StepFun ASR fallback triggered: {exc}"

    # Path B: OMNI multimodal audio (acts as primary ASR fallback when StepFun key is empty,
    # AND provides native vocal/tone/sincerity diagnosis!)
    if ms.omni.api_key and (not transcript or need_vocal_diag):
        audio_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
        data_uri = f"data:audio/wav;base64,{audio_b64}"
        wav_dur_s = 0.0
        try:
            with wave.open(str(wav_path), "rb") as wf:
                wav_dur_s = round(wf.getnframes() / max(wf.getframerate(), 1), 1)
        except Exception:
            wav_dur_s = 0.0

        if not transcript:
            dur_hint = f"音频总时长为 {wav_dur_s} 秒。" if wav_dur_s > 0 else ""
            prompt = (
                "你是一位严谨的语音转写与口语声学诊断助手。\n"
                f"任务1（最高优先级）：逐字原样转写这段音频，并按自然停顿拆分为完整句子，尽量准确标注每句的起止秒数（start_s / end_s）。{dur_hint}\n"
                "【铁律】绝不要润色或删掉口语填充词！必须如实保留所有“嗯、呃、啊、那个、然后、就是、其实、um、uh”以及重复词和卡顿。\n"
                "任务2：请凭真实听觉，评估说话人的声音活力、语调起伏、情绪真诚度与节奏感。\n"
                f"练习上下文：{context_hint or '即兴口语表达练习'}\n\n"
                "请严格只输出一个 JSON 对象，格式如下：\n"
                "{\n"
                '  "transcript": "完整逐字转写文本（保留所有填充词和标点；如果音频几乎无有效人声，填空字符串）",\n'
                '  "segments": [{"text": "按自然停顿拆分出的第1句", "start_s": 0.4, "end_s": 4.2}],\n'
                '  "vocal_diag": {\n'
                '    "tone_energy_score": 78,\n'
                '    "sincerity_note": "用1句具体的中文描述你听到的声音感染力/真诚度/紧张度",\n'
                '    "pace_feel": "偏快/适中/偏慢",\n'
                '    "pitch_impression": "有起伏/略平直/开场偏紧"\n'
                "  }\n"
                "}"
            )
        else:
            prompt = (
                "你是一位沟通与声音教练。请仅基于这段音频的真实听觉特征，评估说话人的声音活力、语调起伏、情绪真诚度与紧张度。\n"
                f"练习上下文：{context_hint or '即兴口语表达练习'}\n"
                "严格只输出一个 JSON 对象：\n"
                '{"vocal_diag": {"tone_energy_score": 80, "sincerity_note": "1句具体中文听觉点评", "pace_feel": "适中", "pitch_impression": "有起伏"}}'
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
            "max_tokens": 2200,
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
                content = res_json["choices"][0]["message"].get("content") or ""
                parsed = _extract_json_object(content)
                if not transcript:
                    transcript = (parsed.get("transcript") or "").strip()
                    segs = parsed.get("segments")
                    if isinstance(segs, list) and segs:
                        has_ts = False
                        for item in segs:
                            if isinstance(item, dict):
                                txt = str(item.get("text") or "").strip()
                                if not txt:
                                    continue
                                seg_entry: dict[str, Any] = {"text": txt}
                                if "start_s" in item and "end_s" in item:
                                    try:
                                        seg_entry["start_s"] = float(item["start_s"])
                                        seg_entry["end_s"] = float(item["end_s"])
                                        has_ts = True
                                    except (TypeError, ValueError):
                                        pass
                                raw_segments.append(seg_entry)
                            else:
                                s_clean = str(item).strip()
                                if s_clean:
                                    raw_segments.append({"text": s_clean})
                        if has_ts:
                            timestamp_source = "omni"
                    else:
                        sents = parsed.get("sentences") or []
                        if isinstance(sents, list):
                            for s in sents:
                                s_clean = str(s).strip()
                                if s_clean:
                                    raw_segments.append({"text": s_clean})
                    engine_used = f"{ms.omni.model} (OMNI Audio)"
                if isinstance(parsed.get("vocal_diag"), dict):
                    vocal_diag.update(parsed["vocal_diag"])
        except Exception as exc:
            vocal_diag["omni_error"] = str(exc)[:200]

    return {
        "engine": engine_used,
        "timestamp_source": timestamp_source,
        "transcript": transcript,
        "raw_segments": raw_segments,
        "vocal_diag": vocal_diag,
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
        msg = res_json["choices"][0]["message"]
        content = msg.get("content") or ""
        return _extract_json_object(content)
