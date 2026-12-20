"""iTALK Stage-1 Local Prototype FastAPI Application."""

from __future__ import annotations

import json
import tempfile
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from urllib.parse import urlencode

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ai_clients, audio_dsp, curriculum, db, evaluator, test_support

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


class PurchaseItemRequest(BaseModel):
    item_key: str
    quantity: int = 1


class UserSettingsRequest(BaseModel):
    practice_language: str


class TestTuneProfileRequest(BaseModel):
    energy: int | None = None
    amethysts: int | None = None
    amethysts_delta: int | None = None
    streak_freeze_left: int | None = None
    xp_delta: int | None = None


class TestBuildComboRequest(BaseModel):
    warmup_code: str = "M01"
    warmup_item_id: str | None = None
    warmup_card_ids: list[str] | None = None
    warmup_interval_ms: int | None = None
    warmup_custom_text: str | None = None
    warmup_custom_title: str | None = None
    warmup_target_reps: int | None = None
    practice_code: str = "M07"
    practice_item_id: str | None = None
    practice_overrides: dict[str, Any] = Field(default_factory=dict)
    tip_index: int | None = None
    persist_daily_combo: bool = False


class TestSynthesizeRequest(BaseModel):
    text: str = ""
    lang: str = "zh"
    mode: str = "sapi"
    pause_ms: int = 0


class TestResetRequest(BaseModel):
    scope: str = "all"  # all | reroll_only
    target_user: str = "sandbox"  # sandbox | production
    confirm_production: bool = False


class TestSeedRequest(BaseModel):
    preset: str = "fresh"


class TestMockPreviewRequest(BaseModel):
    kind: str = "feedback_clean"
    warmup_payload: dict[str, Any] | None = None
    practice_payload: dict[str, Any] | None = None


def _resolve_user_id(
    x_italk_user_id: str | None = Header(default=None, alias="X-iTALK-User-Id"),
) -> str:
    if (
        x_italk_user_id == db.TEST_SANDBOX_USER_ID
        and test_support.is_test_mode_allowed()
    ):
        return db.TEST_SANDBOX_USER_ID
    return db.DEFAULT_USER_ID


def _require_test_mode() -> None:
    if not test_support.is_test_mode_allowed():
        raise HTTPException(status_code=403, detail="当前环境未开启测试模式（ITALK_ALLOW_TEST_MODE=0）。")


@app.get("/")
async def index():
    index_html = STATIC_DIR / "index.html"
    if not index_html.exists():
        return {"message": "iTALK Prototype API running. Frontend static/index.html not yet generated."}
    return FileResponse(index_html)


@app.get("/test")
async def test_mode_entry(request: Request):
    _require_test_mode()
    params = dict(request.query_params)
    params["test"] = "1"
    return RedirectResponse(url=f"/?{urlencode(params)}", status_code=307)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "models": ai_clients.get_model_status(),
        "test_mode_allowed": test_support.is_test_mode_allowed(),
        "test_mode_default": test_support.is_test_mode_default(),
    }


@app.get("/api/bootstrap")
async def bootstrap(user_id: str = Depends(_resolve_user_id)):
    today_str = date.today().isoformat()
    profile = db.get_profile(user_id=user_id)
    lang_pref = profile.get("practice_language", "zh")
    override = db.get_daily_combo_override(today_str, user_id=user_id)
    if override:
        daily_combo = override["combo"]
        reroll_remaining = max(0, 1 - int(override.get("reroll_count") or 0))
    else:
        daily_combo = curriculum.get_daily_combo(lang_pref=lang_pref)
        reroll_remaining = 1
    model_status = ai_clients.get_model_status()
    return {
        "profile": profile,
        "shop_items": db.list_shop_items(user_id=user_id, profile=profile),
        "daily_combo": daily_combo,
        "reroll_remaining": reroll_remaining,
        "studio": curriculum.get_studio_catalog(lang=lang_pref),
        "models": model_status,
        "achievements": db.list_achievements(user_id=user_id, profile=profile),
        "achievement_branches": db.ACHIEVEMENT_BRANCHES,
        "latency_model": db.get_latency_model(model_status["asr"]["active_engine"]),
        "test_mode": {
            "allowed": test_support.is_test_mode_allowed(),
            "default_enabled": test_support.is_test_mode_default(),
            "active_user_id": user_id,
            "is_sandbox": user_id == db.TEST_SANDBOX_USER_ID,
        },
    }


@app.post("/api/profile/settings")
async def update_profile_settings(
    body: UserSettingsRequest,
    user_id: str = Depends(_resolve_user_id),
):
    """Persist user practice_language ('zh' | 'random' | 'en') and align today's combo immediately."""
    try:
        profile = db.update_user_settings(
            user_id=user_id,
            practice_language=body.practice_language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    today = date.today()
    today_str = today.isoformat()
    lang_pref = profile["practice_language"]
    override = db.get_daily_combo_override(today_str, user_id=user_id)
    if override:
        old_combo = override["combo"]
        w_code = old_combo["warmup"]["code"]
        p_code = old_combo["practice"]["code"]
        session_lang = curriculum.resolve_practice_language(lang_pref)
        new_combo = {
            "date": today_str,
            "lang": session_lang,
            "theme_title": f"{curriculum.WARMUP_META[w_code]['name']} × {curriculum.PRACTICE_META[p_code]['name']}",
            "warmup": curriculum.get_warmup_payload(w_code, lang=session_lang),
            "practice": curriculum.get_practice_payload(p_code, lang=session_lang),
            "tip": old_combo.get("tip") or curriculum.DAILY_TIPS[today.toordinal() % len(curriculum.DAILY_TIPS)],
        }
        reroll_cnt = int(override.get("reroll_count") or 0)
        db.set_daily_combo_override(
            combo_date=today_str,
            warmup_code=w_code,
            practice_code=p_code,
            combo=new_combo,
            reroll_count=reroll_cnt,
            user_id=user_id,
        )
        daily_combo = new_combo
        reroll_remaining = max(0, 1 - reroll_cnt)
    else:
        daily_combo = curriculum.get_daily_combo(day=today, lang_pref=lang_pref)
        reroll_remaining = 1

    return {
        "profile": profile,
        "daily_combo": daily_combo,
        "reroll_remaining": reroll_remaining,
    }


@app.post("/api/practice/start")
async def start_daily_practice(user_id: str = Depends(_resolve_user_id)):
    """Consume 5 energy immediately when user clicks Start on a 3-minute practice."""
    try:
        return db.consume_practice_energy(user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/shop/purchase")
async def shop_purchase(
    body: PurchaseItemRequest,
    user_id: str = Depends(_resolve_user_id),
):
    """Purchase Energy (1:1) or Streak Shield (5 amethysts, max 2) with amethysts."""
    try:
        return db.purchase_item(
            body.item_key,
            body.quantity,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/daily-combo/reroll")
async def reroll_daily_combo(user_id: str = Depends(_resolve_user_id)):
    today_str = date.today().isoformat()
    profile = db.get_profile(user_id=user_id)
    lang_pref = profile.get("practice_language", "zh")
    override = db.get_daily_combo_override(today_str, user_id=user_id)
    if override and int(override.get("reroll_count") or 0) >= 1:
        raise HTTPException(status_code=409, detail="今日换一换次数已用完，明天再来试试吧")
    base_combo = override["combo"] if override else curriculum.get_daily_combo(lang_pref=lang_pref)
    next_combo = curriculum.reroll_daily_combo(
        current_warmup_code=base_combo["warmup"]["code"],
        current_practice_code=base_combo["practice"]["code"],
        lang_pref=lang_pref,
    )
    saved = db.save_daily_combo_override(
        combo_date=today_str,
        warmup_code=next_combo["warmup"]["code"],
        practice_code=next_combo["practice"]["code"],
        combo=next_combo,
        user_id=user_id,
    )
    return {
        "daily_combo": next_combo,
        "reroll_remaining": max(0, 1 - int(saved["reroll_count"])),
    }


@app.get("/api/prompt/warmup/{code}")
async def get_new_warmup(code: str, lang: str = "zh"):
    return curriculum.get_warmup_payload(code.upper(), lang=lang)


@app.get("/api/prompt/practice/{code}")
async def get_new_practice(code: str, lang: str = "zh"):
    return curriculum.get_practice_payload(code.upper(), lang=lang)


async def _save_upload_and_transcode(audio: UploadFile, tmp_dir: Path) -> Path:
    raw_bytes = await audio.read()
    if len(raw_bytes) < 512:
        raise HTTPException(status_code=400, detail="录音文件过小或为空，请重新录制。")
    if len(raw_bytes) > 6 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="音频文件超过 6MB 限制。")
    suffix = Path(audio.filename or "recording.wav").suffix or ".wav"
    raw_path = tmp_dir / f"upload{suffix}"
    raw_path.write_bytes(raw_bytes)
    wav_path = tmp_dir / "normalized_16k.wav"
    try:
        audio_dsp.convert_to_wav16k(raw_path, wav_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法解析 WAV 音频格式: {exc}") from exc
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
    user_id: str = Depends(_resolve_user_id),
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
            user_id=user_id,
        )


@app.post("/api/practice/analyze")
async def analyze_practice(
    audio: UploadFile = File(...),
    practice_type: str = Form("M07"),
    payload_json: str = Form("{}"),
    events_json: str = Form("{}"),
    warmup_type: str | None = Form(None),
    warmup_metrics_json: str | None = Form(None),
    user_id: str = Depends(_resolve_user_id),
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
            user_id=user_id,
        )


@app.post("/api/sessions/{session_id}/reflect")
async def reflect_session(
    session_id: str,
    body: ReflectionRequest,
    user_id: str = Depends(_resolve_user_id),
):
    if session_id.startswith("mock-preview-") and test_support.is_test_mode_allowed():
        all_ach = db.list_achievements(user_id=user_id)
        return {
            "saved": True,
            "is_mock_preview": True,
            "session": {
                "id": session_id,
                "reflection_good": body.reflection_good,
                "reflection_next_focus": body.reflection_next_focus,
            },
            "profile": db.get_profile(user_id=user_id),
            "newly_unlocked_achievements": all_ach[:1],
            "achievements": all_ach,
        }
    updated = db.save_reflection(session_id, body.reflection_good, body.reflection_next_focus)
    if not updated:
        raise HTTPException(status_code=404, detail="未找到对应的练习记录。")
    newly_unlocked, all_achievements = db.evaluate_and_unlock_achievements(session_id, user_id=user_id)
    return {
        "saved": True,
        "session": updated,
        "profile": db.get_profile(user_id=user_id),
        "newly_unlocked_achievements": newly_unlocked,
        "achievements": all_achievements,
    }


@app.get("/api/weekly-report")
async def weekly_report(refresh: bool = False, user_id: str = Depends(_resolve_user_id)):
    return await evaluator.build_weekly_report(force_refresh=refresh, user_id=user_id)


@app.get("/api/sessions")
async def list_sessions(limit: int = 14, user_id: str = Depends(_resolve_user_id)):
    return {"sessions": db.list_recent_sessions(limit=limit, user_id=user_id)}


# =========================================================================
# TEST MODE API ROUTES (External Test Workbench — zero impact on user UI)
# =========================================================================


@app.get("/api/test/catalog")
async def test_catalog(
    user_id: str = Depends(_resolve_user_id),
    _: None = Depends(_require_test_mode),
):
    model_status = ai_clients.get_model_status()
    return {
        "catalog": curriculum.get_full_test_catalog(),
        "models": model_status,
        "latency_model": db.get_latency_model(model_status["asr"]["active_engine"]),
        "active_user_id": user_id,
        "sandbox_summary": db.get_user_stats_summary(db.TEST_SANDBOX_USER_ID),
        "production_summary": db.get_user_stats_summary(db.DEFAULT_USER_ID),
        "test_mode_default": test_support.is_test_mode_default(),
    }


@app.post("/api/test/build-combo")
async def test_build_combo(
    body: TestBuildComboRequest,
    user_id: str = Depends(_resolve_user_id),
    _: None = Depends(_require_test_mode),
):
    warmup = curriculum.build_warmup_payload(
        body.warmup_code,
        item_id=body.warmup_item_id,
        card_ids=body.warmup_card_ids,
        interval_ms=body.warmup_interval_ms,
        custom_text=body.warmup_custom_text,
        custom_title=body.warmup_custom_title,
        target_reps=body.warmup_target_reps,
    )
    practice = curriculum.build_practice_payload(
        body.practice_code,
        item_id=body.practice_item_id,
        overrides=body.practice_overrides,
    )
    today = date.today()
    tips = curriculum.DAILY_TIPS
    tip_idx = (
        max(0, min(len(tips) - 1, int(body.tip_index)))
        if body.tip_index is not None
        else (today.toordinal() % len(tips))
    )
    combo = {
        "date": today.isoformat(),
        "theme_title": f"{warmup['name']} × {practice['name']}",
        "warmup": warmup,
        "practice": practice,
        "tip": tips[tip_idx],
    }
    reroll_remaining = 1
    if body.persist_daily_combo:
        saved = db.set_daily_combo_override(
            combo_date=today.isoformat(),
            warmup_code=warmup["code"],
            practice_code=practice["code"],
            combo=combo,
            reroll_count=0,
            user_id=user_id,
        )
        reroll_remaining = max(0, 1 - int(saved["reroll_count"]))
    return {
        "daily_combo": combo,
        "reroll_remaining": reroll_remaining,
    }


@app.post("/api/test/synthesize-speech")
async def test_synthesize_speech(
    body: TestSynthesizeRequest,
    _: None = Depends(_require_test_mode),
):
    wav_bytes, engine = test_support.synthesize_speech_wav(
        body.text,
        lang=body.lang,
        mode=body.mode,
        pause_ms=body.pause_ms,
    )
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "X-iTALK-TTS-Engine": engine,
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/test/reset")
async def test_reset(
    body: TestResetRequest,
    _: None = Depends(_require_test_mode),
):
    target_uid = db.DEFAULT_USER_ID if body.target_user == "production" else db.TEST_SANDBOX_USER_ID
    if target_uid == db.DEFAULT_USER_ID and body.scope == "all" and not body.confirm_production:
        raise HTTPException(
            status_code=400,
            detail="清空正式账号数据需要明确确认（confirm_production=true）。",
        )
    if body.scope == "reroll_only":
        db.reset_daily_reroll(user_id=target_uid)
    else:
        db.reset_local_data(user_id=target_uid, clear_timings=(target_uid == db.DEFAULT_USER_ID))
    return {
        "ok": True,
        "target_user": body.target_user,
        "scope": body.scope,
        "summary": db.get_user_stats_summary(target_uid),
    }


@app.post("/api/test/seed")
async def test_seed(
    body: TestSeedRequest,
    _: None = Depends(_require_test_mode),
):
    try:
        result = test_support.seed_sandbox_preset(body.preset, user_id=db.TEST_SANDBOX_USER_ID)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@app.post("/api/test/mock-preview")
async def test_mock_preview(
    body: TestMockPreviewRequest,
    user_id: str = Depends(_resolve_user_id),
    _: None = Depends(_require_test_mode),
):
    return test_support.build_mock_preview(
        body.kind,
        warmup_payload=body.warmup_payload,
        practice_payload=body.practice_payload,
        user_id=user_id,
    )


@app.post("/api/test/profile-tune")
async def test_profile_tune(
    body: TestTuneProfileRequest,
    _: None = Depends(_require_test_mode),
):
    tuned = db.tune_profile_economy(
        user_id=db.TEST_SANDBOX_USER_ID,
        energy=body.energy,
        amethysts=body.amethysts,
        amethysts_delta=body.amethysts_delta,
        streak_freeze_left=body.streak_freeze_left,
        xp_delta=body.xp_delta,
    )
    profile = tuned["profile"]
    return {
        "ok": True,
        "profile": profile,
        "amethyst_reward": tuned["amethyst_reward"],
        "shop_items": db.list_shop_items(db.TEST_SANDBOX_USER_ID, profile=profile),
        "summary": db.get_user_stats_summary(db.TEST_SANDBOX_USER_ID),
    }
