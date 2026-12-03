"""iTALK Stage-1 Local Prototype FastAPI Application."""

from __future__ import annotations

import json
import tempfile
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ai_clients, audio_dsp, curriculum, db, evaluator

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="即席 iTALK · Stage-1 Prototype API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

db.ensure_dirs()
app.mount("/clips", StaticFiles(directory=str(db.CLIPS_DIR)), name="clips")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ReflectionRequest(BaseModel):
    reflection_good: str = ""
    reflection_next_focus: str = ""


@app.get("/")
async def index():
    index_html = STATIC_DIR / "index.html"
    if not index_html.exists():
        return {"message": "iTALK Prototype API running. Frontend static/index.html not yet generated."}
    return FileResponse(index_html)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "models": ai_clients.get_model_status(),
    }


@app.get("/api/bootstrap")
async def bootstrap():
    today_str = date.today().isoformat()
    override = db.get_daily_combo_override(today_str)
    if override:
        daily_combo = override["combo"]
        reroll_remaining = max(0, 1 - int(override.get("reroll_count") or 0))
    else:
        daily_combo = curriculum.get_daily_combo()
        reroll_remaining = 1
    model_status = ai_clients.get_model_status()
    return {
        "profile": db.get_profile(),
        "daily_combo": daily_combo,
        "reroll_remaining": reroll_remaining,
        "studio": curriculum.get_studio_catalog(),
        "models": model_status,
        "achievements": db.list_achievements(),
        "latency_model": db.get_latency_model(model_status["asr"]["active_engine"]),
    }


@app.post("/api/daily-combo/reroll")
async def reroll_daily_combo():
    today_str = date.today().isoformat()
    override = db.get_daily_combo_override(today_str)
    if override and int(override.get("reroll_count") or 0) >= 1:
        raise HTTPException(status_code=409, detail="今日换一换次数已用完，明天再来试试吧")
    base_combo = override["combo"] if override else curriculum.get_daily_combo()
    next_combo = curriculum.reroll_daily_combo(
        current_warmup_code=base_combo["warmup"]["code"],
        current_practice_code=base_combo["practice"]["code"],
    )
    saved = db.save_daily_combo_override(
        combo_date=today_str,
        warmup_code=next_combo["warmup"]["code"],
        practice_code=next_combo["practice"]["code"],
        combo=next_combo,
    )
    return {
        "daily_combo": next_combo,
        "reroll_remaining": max(0, 1 - int(saved["reroll_count"])),
    }


@app.get("/api/prompt/warmup/{code}")
async def get_new_warmup(code: str):
    return curriculum.get_warmup_payload(code.upper())


@app.get("/api/prompt/practice/{code}")
async def get_new_practice(code: str):
    return curriculum.get_practice_payload(code.upper())


async def _save_upload_and_transcode(audio: UploadFile, tmp_dir: Path) -> Path:
    raw_bytes = await audio.read()
    if len(raw_bytes) < 512:
        raise HTTPException(status_code=400, detail="录音文件过小或为空，请重新录制。")
    if len(raw_bytes) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="音频文件超过 15MB 限制。")
    suffix = Path(audio.filename or "recording.webm").suffix or ".webm"
    raw_path = tmp_dir / f"upload{suffix}"
    raw_path.write_bytes(raw_bytes)
    wav_path = tmp_dir / "normalized_16k.wav"
    try:
        audio_dsp.convert_to_wav16k(raw_path, wav_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法解析音频格式: {exc}") from exc
    return wav_path


def _parse_json_form(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


@app.post("/api/warmup/analyze")
async def analyze_warmup(
    audio: UploadFile = File(...),
    warmup_type: str = Form("M01"),
    payload_json: str = Form("{}"),
    events_json: str = Form("{}"),
):
    payload = _parse_json_form(payload_json, {})
    events = _parse_json_form(events_json, {})
    with tempfile.TemporaryDirectory(prefix="italk_warmup_") as td:
        wav_path = await _save_upload_and_transcode(audio, Path(td))
        return await evaluator.evaluate_warmup(
            wav_path=wav_path,
            warmup_type=warmup_type.upper(),
            payload=payload,
            events=events,
        )


@app.post("/api/practice/analyze")
async def analyze_practice(
    audio: UploadFile = File(...),
    practice_type: str = Form("M07"),
    payload_json: str = Form("{}"),
    events_json: str = Form("{}"),
    warmup_type: str | None = Form(None),
    warmup_metrics_json: str | None = Form(None),
):
    payload = _parse_json_form(payload_json, {})
    events = _parse_json_form(events_json, {})
    warmup_metrics = _parse_json_form(warmup_metrics_json, None)

    with tempfile.TemporaryDirectory(prefix="italk_practice_") as td:
        wav_path = await _save_upload_and_transcode(audio, Path(td))
        return await evaluator.evaluate_practice(
            wav_path=wav_path,
            practice_type=practice_type.upper(),
            payload=payload,
            events=events,
            warmup_type=warmup_type.upper() if warmup_type else None,
            warmup_metrics=warmup_metrics,
        )


@app.post("/api/sessions/{session_id}/reflect")
async def reflect_session(session_id: str, body: ReflectionRequest):
    updated = db.save_reflection(session_id, body.reflection_good, body.reflection_next_focus)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到对应的练习记录。")
    newly_unlocked, all_achievements = db.evaluate_and_unlock_achievements(session_id)
    return {
        "saved": True,
        "session": updated,
        "profile": db.get_profile(),
        "newly_unlocked_achievements": newly_unlocked,
        "achievements": all_achievements,
    }


@app.get("/api/weekly-report")
async def weekly_report(refresh: bool = False):
    return await evaluator.build_weekly_report(force_refresh=refresh)


@app.get("/api/sessions")
async def list_sessions(limit: int = 14):
    return {"sessions": db.list_recent_sessions(limit=limit)}
