"""iTALK Stage-1 Local Prototype FastAPI Application."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import sys
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from urllib.parse import urlencode

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    ai_clients,
    audio_dsp,
    auth,
    curriculum,
    db,
    evaluator,
    llm_guard,
    mailer,
    obs_log,
    pg_client,
    storage,
    test_support,
)
from .errors import ApiError

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    auth.ensure_local_admin()
    yield


app = FastAPI(
    title="即席 iTALK · Stage-1 Prototype API",
    version="0.2.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.exception_handler(ApiError)
async def _api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code},
        headers=headers,
    )


@app.middleware("http")
async def _csrf_origin_guard(request: Request, call_next):
    """Reject cross-site state-changing requests (SameSite=Lax is the first line)."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
        origin = (request.headers.get("origin") or "").strip()
        if origin:
            allowed = {request.headers.get("host", "")}
            public_origin = os.getenv("ITALK_PUBLIC_ORIGIN", "").strip().rstrip("/")
            if public_origin:
                allowed.add(public_origin.split("://", 1)[-1].split("/", 1)[0])
            origin_host = origin.split("://", 1)[-1].split("/", 1)[0]
            if origin_host not in allowed:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "请求来源校验失败。", "code": "BAD_ORIGIN"},
                )
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    return response


db.ensure_dirs()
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


class SignupCodeRequest(BaseModel):
    email: str
    invite_code: str = ""


class SignupVerifyRequest(BaseModel):
    email: str
    invite_code: str = ""
    code: str
    gesture: Any = None


class LoginRequest(BaseModel):
    identifier: str
    gesture: Any = None


class EmailCodeRequest(BaseModel):
    email: str


class ResetGestureRequest(BaseModel):
    email: str
    code: str
    gesture: Any = None


class GestureOnlyRequest(BaseModel):
    gesture: Any = None


class AdminTokenVerifyRequest(BaseModel):
    challenge: str
    token: str


class AdminInviteRequest(BaseModel):
    expires_in_days: int | None = None


class AdminSettingsRequest(BaseModel):
    signup_open: bool | None = None
    invite_expires_in_days: int | None = None
    asr_engine: str | None = None


def _client_ip(request: Request) -> str:
    """Trust EdgeOne's EO-Connecting-IP; fall back to client host (localhost/tests)."""
    eo_ip = (request.headers.get("eo-connecting-ip") or "").strip()
    if eo_ip:
        return eo_ip
    return request.client.host if request.client else "unknown"


SANDBOX_OPT_OUT_COOKIE = "italk_sandbox_optout"


def _sandbox_public_account() -> dict[str, Any]:
    """Public account projection for the local Test Mode sandbox (never persisted).

    ``role`` is ``admin`` only when the local-only ``ITALK_LOCAL_SANDBOX_ADMIN``
    switch is on (non-production + SQLite + test mode); otherwise ``user``.
    """
    is_admin = test_support.is_local_sandbox_admin_enabled()
    flags: dict[str, Any] = {"sandbox": True}
    if is_admin:
        flags["local_sandbox_admin"] = True
    return {
        "id": db.TEST_SANDBOX_USER_ID,
        "email": "sandbox@italk.local",
        "username": None,
        "role": "admin" if is_admin else "user",
        "status": "active",
        "seat_no": None,
        "flags": flags,
    }


def _sandbox_account(request: Request) -> dict[str, Any] | None:
    """Local test-mode only: explicit sandbox header maps to the isolated sandbox user."""
    if (
        test_support.is_test_mode_allowed()
        and request.headers.get("X-iTALK-User-Id") == db.TEST_SANDBOX_USER_ID
    ):
        return _sandbox_public_account()
    return None


def _local_auto_login_effective(request: Request) -> bool:
    """True only in the local SQLite sandbox after a fresh launch.

    The opt-out marker comes from ``auth_logout``: an explicit logout in local
    auto-login mode stops silently re-entering until the marker cookie expires
    or is removed (fresh launch without that cookie auto-enters again).
    """
    if not test_support.is_local_auto_login_enabled():
        return False
    if request.cookies.get(SANDBOX_OPT_OUT_COOKIE) == "1":
        return False
    return True


def _request_account(request: Request) -> dict[str, Any] | None:
    """Resolve the effective account: sandbox header → session cookie → local auto-login."""
    sandbox = _sandbox_account(request)
    if sandbox is not None:
        return sandbox
    account = auth.get_session_account(request.cookies.get(auth.SESSION_COOKIE))
    if account is not None:
        return account
    if _local_auto_login_effective(request):
        return _sandbox_public_account()
    return None


def _require_account(request: Request) -> dict[str, Any]:
    """Resolve the logged-in account from the HttpOnly session cookie (401 otherwise)."""
    account = _request_account(request)
    if account is None:
        raise ApiError("请先登录。", 401, "AUTH_REQUIRED")
    return account


def _require_active_account(account: dict[str, Any] = Depends(_require_account)) -> dict[str, Any]:
    if account.get("status") == "pending_review":
        raise ApiError("试用名额审核中，请等待管理员确认。", 403, "PENDING_REVIEW")
    if account.get("status") != "active":
        raise ApiError("该账号已停用。", 403, "ACCOUNT_DISABLED")
    return account


def _require_active_user_id(account: dict[str, Any] = Depends(_require_active_account)) -> str:
    return account["id"]


def _require_admin(account: dict[str, Any] = Depends(_require_active_account)) -> dict[str, Any]:
    if account.get("role") != "admin":
        raise ApiError("仅管理员可以访问该接口。", 403, "ADMIN_REQUIRED")
    return account


def _ensure_device_cookie(request: Request, response: Response) -> str:
    """Return the hashed device id, issuing a long-lived HttpOnly cookie when absent."""
    token, device_hash, is_new = auth.device_context(request)
    if is_new:
        auth.set_device_cookie(response, token)
    return device_hash


def _auth_success(account: dict[str, Any], device_hash: str, response: Response, ip_hash: str) -> dict[str, Any]:
    token, _expires = auth.create_session(account["id"], ip_hash)
    auth.set_session_cookie(response, token, auth.session_max_age())
    trial = auth.get_trial_status(device_hash)
    return {
        "ok": True,
        "authenticated": True,
        "account": auth.public_account(account),
        "trial": trial,
        "is_admin": account.get("role") == "admin",
        "admin_setup_available": auth.admin_setup_available(),
    }


def _require_test_mode() -> None:
    if not test_support.is_test_mode_allowed():
        raise HTTPException(status_code=403, detail="当前环境未开启测试模式（ITALK_ALLOW_TEST_MODE=0）。")


def _test_mode_bypass(request: Request) -> bool:
    """Local Test Workbench only: skip attempt entitlement for direct audio injection."""
    return (
        test_support.is_test_mode_allowed()
        and request.headers.get("X-iTALK-Test-Bypass") == "1"
    )


# =========================================================================
# AUTH / TRIAL / GUEST API ROUTES
# =========================================================================


@app.get("/api/auth/session")
async def auth_session(request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    trial = auth.get_trial_status(device_hash)
    auto_login_suppressed = (
        test_support.is_local_auto_login_enabled()
        and request.cookies.get(SANDBOX_OPT_OUT_COOKIE) == "1"
    )
    account = _request_account(request)
    if account is None:
        return {
            "authenticated": False,
            "trial": trial,
            "admin_setup_available": auth.admin_setup_available(),
            "local_auto_login": test_support.is_local_auto_login_enabled(),
            "local_auto_login_suppressed": auto_login_suppressed,
        }
    is_sandbox = account.get("id") == db.TEST_SANDBOX_USER_ID
    return {
        "authenticated": True,
        "account": auth.public_account(account),
        "trial": trial,
        "is_admin": account.get("role") == "admin",
        "admin_setup_available": auth.admin_setup_available(),
        "is_sandbox": is_sandbox,
        "local_auto_login": test_support.is_local_auto_login_enabled(),
        "local_auto_login_suppressed": auto_login_suppressed,
    }


@app.post("/api/auth/signup/request-code")
async def auth_signup_request_code(body: SignupCodeRequest, request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    ip_hash = auth.hash_ip(_client_ip(request))
    return auth.request_signup_code(body.email, body.invite_code, ip_hash, device_hash)


@app.post("/api/auth/signup/verify")
async def auth_signup_verify(body: SignupVerifyRequest, request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    ip_hash = auth.hash_ip(_client_ip(request))
    account = auth.redeem_signup(
        body.email,
        body.invite_code,
        body.code,
        body.gesture,
        ip_hash,
        device_hash,
        ua_hash="",
    )
    return _auth_success(account, device_hash, response, ip_hash)


@app.post("/api/auth/login")
async def auth_login(body: LoginRequest, request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    ip_hash = auth.hash_ip(_client_ip(request))
    result = auth.login(body.identifier, body.gesture, ip_hash)
    if isinstance(result, dict) and result.get("requires_admin_token"):
        # Admin step 1: gesture accepted, but no session until ADMIN_TOKEN is verified.
        result.setdefault("ok", True)
        return result
    return _auth_success(result, device_hash, response, ip_hash)


@app.post("/api/auth/admin/verify-token")
async def auth_admin_verify_token(
    body: AdminTokenVerifyRequest, request: Request, response: Response
):
    """Admin step 2: verify ADMIN_TOKEN against the short-lived gesture challenge."""
    device_hash = _ensure_device_cookie(request, response)
    ip_hash = auth.hash_ip(_client_ip(request))
    account = auth.verify_admin_token(body.challenge, body.token, ip_hash)
    return _auth_success(account, device_hash, response, ip_hash)


@app.post("/api/auth/login/request-code")
async def auth_login_request_code(body: EmailCodeRequest, request: Request):
    ip_hash = auth.hash_ip(_client_ip(request))
    return auth.request_login_code(body.email, ip_hash)


@app.post("/api/auth/login/verify-code")
async def auth_login_verify_code(body: ResetGestureRequest, request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    ip_hash = auth.hash_ip(_client_ip(request))
    account = auth.reset_gesture_via_code(body.email, body.code, body.gesture, ip_hash)
    return _auth_success(account, device_hash, response, ip_hash)


@app.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    auth.revoke_session(request.cookies.get(auth.SESSION_COOKIE))
    auth.clear_session_cookie(response)
    # Local sandbox convenience only: after an explicit logout, stop silently
    # re-entering the sandbox so the landing / login flow can be tested.
    if test_support.is_local_auto_login_enabled():
        response.set_cookie(
            key=SANDBOX_OPT_OUT_COOKIE,
            value="1",
            max_age=None,  # browser-session cookie: a fresh launch auto-enters again
            httponly=True,
            secure=auth.cookie_secure(),
            samesite="lax",
            path="/",
        )
    return {"ok": True}


@app.post("/api/auth/local-auto-login")
async def auth_local_auto_login(request: Request, response: Response):
    """Local sandbox only: clear the logout opt-out and enter as the sandbox account."""
    if not test_support.is_local_auto_login_enabled():
        raise ApiError("本地免登录未开启。", 403, "LOCAL_AUTO_LOGIN_DISABLED")
    response.delete_cookie(key=SANDBOX_OPT_OUT_COOKIE, path="/")
    device_hash = _ensure_device_cookie(request, response)
    trial = auth.get_trial_status(device_hash)
    sandbox = _sandbox_public_account()
    return {
        "ok": True,
        "authenticated": True,
        "account": auth.public_account(sandbox),
        "trial": trial,
        "is_admin": sandbox.get("role") == "admin",
        "admin_setup_available": auth.admin_setup_available(),
        "is_sandbox": True,
        "local_auto_login": True,
        "local_auto_login_suppressed": False,
    }


@app.get("/api/trial/status")
async def trial_status(request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    return {"trial": auth.get_trial_status(device_hash)}


@app.get("/api/guest/status")
async def guest_status(request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    return auth.guest_status(device_hash)


@app.post("/api/guest/start")
async def guest_start(request: Request, response: Response):
    """Guest trial: one 3-minute run per device. No LLM, no audio upload, no persistence."""
    device_hash = _ensure_device_cookie(request, response)
    ip_hash = auth.hash_ip(_client_ip(request))
    result = auth.start_guest(device_hash, ip_hash)
    combo = curriculum.get_daily_combo(lang_pref="random")
    return {
        **result,
        "combo": combo,
        "warmup_seconds": 30,
        "practice_seconds": 90,
        "notice": "游客试玩：不保存录音，不提供 AI 评分与切片，仅可体验一次。",
    }


@app.post("/api/guest/complete")
async def guest_complete(request: Request, response: Response):
    device_hash = _ensure_device_cookie(request, response)
    auth.complete_guest(device_hash)
    return {"ok": True}


@app.get("/")
async def index():
    index_html = STATIC_DIR / "index.html"
    if not index_html.exists():
        return {"message": "iTALK Prototype API running. Frontend static/index.html not yet generated."}
    return FileResponse(index_html)


@app.get("/admin")
async def admin_page():
    admin_html = STATIC_DIR / "admin.html"
    if not admin_html.exists():
        raise HTTPException(status_code=404, detail="管理台页面尚未就绪。")
    return FileResponse(admin_html)


@app.get("/test")
async def test_mode_entry(request: Request):
    _require_test_mode()
    params = dict(request.query_params)
    params["test"] = "1"
    return RedirectResponse(url=f"/?{urlencode(params)}", status_code=307)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


def _clip_bytes_response(request: Request, data: bytes, media_type: str) -> Response:
    """Serve a clip with single byte-range support (Safari/WebKit media needs 206)."""
    total = len(data)
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
        "X-Frame-Options": "DENY",
    }
    range_header = (request.headers.get("range") or "").strip()
    if total > 0 and range_header.lower().startswith("bytes=") and "," not in range_header:
        start_s, _, end_s = range_header[6:].strip().partition("-")
        try:
            if start_s == "":
                suffix = int(end_s)
                if suffix <= 0:
                    raise IndexError
                start = max(0, total - suffix)
                end = total - 1
            else:
                start = int(start_s)
                end = total - 1 if end_s == "" else min(int(end_s), total - 1)
                if start < 0:
                    raise ValueError
                if start >= total:
                    raise IndexError
                if end < start:
                    raise ValueError
        except IndexError:
            return Response(
                status_code=416,
                headers={**headers, "Content-Range": f"bytes */{total}"},
            )
        except ValueError:
            pass
        else:
            chunk = data[start : end + 1]
            return Response(
                content=chunk,
                status_code=206,
                media_type=media_type,
                headers={
                    **headers,
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Length": str(len(chunk)),
                },
            )
    return Response(
        content=data,
        media_type=media_type,
        headers={**headers, "Content-Length": str(total)},
    )


@app.get("/api/clips/{filename}")
async def get_clip(
    request: Request,
    filename: str,
    user_id: str = Depends(_require_active_user_id),
):
    """Authenticated clip delivery. Only the owner of a practice session may fetch it."""
    safe_name = Path(filename).name
    if safe_name != filename or not filename:
        raise HTTPException(status_code=404, detail="未找到音频切片。")
    owned = db.user_owns_clip(user_id, safe_name)
    if not owned and test_support.is_test_mode_allowed() and (
        safe_name.startswith("preview_") or safe_name.startswith("test_")
    ):
        # Local Test Mode demo clips (mock previews / sandbox presets) have no
        # real practice_sessions row.  Only reachable when test mode is on.
        owned = True
    if not owned:
        raise HTTPException(status_code=404, detail="未找到音频切片。")
    media_type = "audio/mpeg" if safe_name.lower().endswith(".mp3") else "audio/wav"
    if storage.is_blob_storage():
        data = storage.read_clip_bytes(safe_name)
        if data is None:
            raise HTTPException(status_code=404, detail="未找到音频切片。")
        return _clip_bytes_response(request, data, media_type)
    clip_path = db.CLIPS_DIR / safe_name
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="未找到音频切片。")
    return FileResponse(
        clip_path,
        media_type=media_type,
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/bootstrap")
async def bootstrap(user_id: str = Depends(_require_active_user_id)):
    today = date.today()
    today_str = today.isoformat()
    model_status = ai_clients.get_model_status()
    active_engine = model_status["asr"]["active_engine"]
    if db.is_pg_backend():
        from . import pg_db

        bundle = pg_db.get_bootstrap_data(
            user_id=user_id,
            active_engine=active_engine,
            today=today,
        )
        profile = bundle["profile"]
        override = bundle["override"]
        achievements = bundle["achievements"]
        latency_model = bundle["latency_model"]
    else:
        profile = db.get_profile(user_id=user_id)
        override = db.get_daily_combo_override(today_str, user_id=user_id)
        achievements = db.list_achievements(user_id=user_id, profile=profile)
        latency_model = db.get_latency_model(active_engine)

    lang_pref = profile.get("practice_language", "zh")
    if override:
        daily_combo = override["combo"]
        reroll_remaining = max(0, 1 - int(override.get("reroll_count") or 0))
    else:
        daily_combo = curriculum.get_daily_combo(lang_pref=lang_pref)
        reroll_remaining = 1
    return {
        "profile": profile,
        "shop_items": db.list_shop_items(user_id=user_id, profile=profile),
        "daily_combo": daily_combo,
        "reroll_remaining": reroll_remaining,
        "studio": curriculum.get_studio_catalog(lang=lang_pref),
        "models": model_status,
        "achievements": achievements,
        "achievement_branches": db.ACHIEVEMENT_BRANCHES,
        "latency_model": latency_model,
        "test_mode": {
            "allowed": test_support.is_test_mode_allowed(),
            "default_enabled": test_support.is_test_mode_default(),
            "local_auto_login": test_support.is_local_auto_login_enabled(),
            "local_sandbox_admin": test_support.is_local_sandbox_admin_enabled(),
            "active_user_id": user_id,
            "is_sandbox": user_id == db.TEST_SANDBOX_USER_ID,
        },
    }


@app.post("/api/profile/settings")
async def update_profile_settings(
    body: UserSettingsRequest,
    user_id: str = Depends(_require_active_user_id),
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
async def start_daily_practice(user_id: str = Depends(_require_active_user_id)):
    """Atomically charge 5 energy and issue the one-time practice attempt."""
    return llm_guard.start_practice_attempt(user_id)


@app.post("/api/shop/purchase")
async def shop_purchase(
    body: PurchaseItemRequest,
    user_id: str = Depends(_require_active_user_id),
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
async def reroll_daily_combo(user_id: str = Depends(_require_active_user_id)):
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
async def get_new_warmup(
    code: str, lang: str = "zh", user_id: str = Depends(_require_active_user_id)
):
    return curriculum.get_warmup_payload(code.upper(), lang=lang)


@app.get("/api/prompt/practice/{code}")
async def get_new_practice(
    code: str, lang: str = "zh", user_id: str = Depends(_require_active_user_id)
):
    return curriculum.get_practice_payload(code.upper(), lang=lang)


async def _save_upload_and_transcode(audio: UploadFile, tmp_dir: Path) -> Path:
    raw_bytes = await audio.read()
    if len(raw_bytes) < 512:
        raise HTTPException(status_code=400, detail="录音文件过小或为空，请重新录制。")
    if len(raw_bytes) > 6 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="音频文件超过 6MB 限制。")
    suffix = Path(audio.filename or "recording.wav").suffix.lower() or ".wav"
    raw_path = tmp_dir / f"upload{suffix}"
    raw_path.write_bytes(raw_bytes)
    if audio_dsp.detect_audio_format(raw_path) == "mp3":
        mp3_path = tmp_dir / "normalized.mp3"
        try:
            audio_dsp.validate_mp3_file(raw_path, mp3_path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"无法解析 MP3 音频格式: {exc}") from exc
        return mp3_path
    wav_path = tmp_dir / "normalized_16k.wav"
    try:
        audio_dsp.convert_to_wav16k(raw_path, wav_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法解析 WAV 音频格式: {exc}") from exc
    return wav_path


def _analysis_timeout_s() -> float:
    """Overall wall-clock budget for an analysis request (< EdgeOne's 120s limit)."""
    try:
        return max(5.0, float(os.getenv("ITALK_ANALYSIS_TIMEOUT_S", "100")))
    except ValueError:
        return 100.0


def _parse_json_form(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _analysis_result_is_fresh(row: dict[str, Any] | None) -> bool:
    """A ``running`` marker is trustworthy only within the backend budget (+ grace)."""
    if not row or str(row.get("status") or "") != "running":
        return False
    raw = str(row.get("updated_at") or "").strip()
    if not raw:
        return False
    try:
        updated = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if updated.tzinfo is not None:
        updated = updated.astimezone(timezone.utc).replace(tzinfo=None)
    age_s = (datetime.now(timezone.utc).replace(tzinfo=None) - updated).total_seconds()
    return age_s <= _analysis_timeout_s() + 30.0


def _prior_analysis_or_raise(
    attempt_id: str | None,
    kind: str,
    user_id: str,
    *,
    enforce_attempt: bool,
) -> dict[str, Any] | None:
    """Return a stored result on idempotent replay; reject a still-running duplicate."""
    if not attempt_id or not enforce_attempt:
        return None
    prior = db.get_analysis_result(attempt_id, kind, user_id)
    if not prior:
        return None
    if str(prior.get("status") or "") == "done" and prior.get("result") is not None:
        return prior["result"]
    if str(prior.get("status") or "") == "running" and _analysis_result_is_fresh(prior):
        raise ApiError(
            "本次分析仍在后台生成，请稍候，结果会自动取回。",
            409,
            "ANALYSIS_RUNNING",
            retry_after=3,
        )
    return None


@app.get("/api/analysis/result")
async def get_analysis_result(
    attempt_id: str,
    kind: str = "practice",
    user_id: str = Depends(_require_active_user_id),
):
    """Recover a completed analysis after a gateway/network drop (owner-only, no-store)."""
    kind_norm = str(kind or "").strip().lower()
    if kind_norm not in ("warmup", "practice"):
        raise ApiError("不支持的分析类型。", 400, "INVALID_ANALYSIS_KIND")
    row = db.get_analysis_result(attempt_id, kind_norm, user_id)
    if not row:
        return JSONResponse({"status": "none"}, headers={"Cache-Control": "no-store"})
    status = str(row.get("status") or "running")
    if status == "done":
        if row.get("result") is None:
            payload = {"status": "failed", "code": "RESULT_MISSING"}
        else:
            payload = {"status": "done", "result": row["result"]}
    elif status == "failed":
        payload = {
            "status": "failed",
            "code": row.get("error_code") or "ANALYSIS_FAILED",
            "message": row.get("error_msg") or "",
        }
    elif _analysis_result_is_fresh(row):
        payload = {"status": "running"}
    else:
        payload = {"status": "failed", "code": "STALE_RUNNING"}
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@app.post("/api/warmup/analyze")
async def analyze_warmup(
    request: Request,
    response: Response,
    audio: UploadFile = File(...),
    warmup_type: str = Form("M01"),
    payload_json: str = Form("{}"),
    events_json: str = Form("{}"),
    acoustics_json: str | None = Form(None),
    attempt_id: str | None = Form(None),
    user_id: str = Depends(_require_active_user_id),
):
    payload = _parse_json_form(payload_json, {})
    events = _parse_json_form(events_json, {})
    precomputed_acoustics = _parse_json_form(acoustics_json, None)
    enforce_attempt = not (
        llm_guard.is_sandbox_user(user_id) or _test_mode_bypass(request)
    )
    replayed = _prior_analysis_or_raise(
        attempt_id, "warmup", user_id, enforce_attempt=enforce_attempt
    )
    trace_id = obs_log.new_trace_id()
    response.headers["X-Trace-Id"] = trace_id
    t0 = time.perf_counter()
    tok = obs_log.set_trace_id(trace_id)

    if replayed is not None:
        obs_log.reset_trace_id(tok)
        response.headers["X-Analysis-Replay"] = "1"
        return replayed

    run_marker = {"started": False}

    async def _run_warmup() -> dict[str, Any]:
        async with llm_guard.analysis_guard(
            user_id, attempt_id, "warmup", enforce_attempt=enforce_attempt
        ):
            if attempt_id:
                db.mark_analysis_result_running(attempt_id, "warmup", user_id)
                run_marker["started"] = True
            with tempfile.TemporaryDirectory(prefix="italk_warmup_") as td:
                wav_path = await _save_upload_and_transcode(audio, Path(td))
                return await evaluator.evaluate_warmup(
                    wav_path=wav_path,
                    warmup_type=warmup_type.upper(),
                    payload=payload,
                    events=events,
                    user_id=user_id,
                    attempt_id=attempt_id,
                    precomputed_acoustics=precomputed_acoustics,
                )

    try:
        result = await asyncio.wait_for(_run_warmup(), timeout=_analysis_timeout_s())
        if attempt_id and run_marker["started"]:
            db.save_analysis_result(attempt_id, "warmup", user_id, result)
        return result
    except asyncio.TimeoutError:
        total_ms = int(round((time.perf_counter() - t0) * 1000))
        if attempt_id and run_marker["started"]:
            db.mark_analysis_result_failed(
                attempt_id, "warmup", user_id, "TIMEOUT_504", f"Exceeded {_analysis_timeout_s()}s"
            )
        obs_log.log_event(
            "analysis_timeout",
            level="error",
            task_type="warmup",
            mode_code=warmup_type.upper(),
            user_id=obs_log.short_user_id(user_id),
            attempt_id=attempt_id,
            total_ms=total_ms,
        )
        db.record_analysis_log(
            {
                "trace_id": trace_id,
                "task_type": "warmup",
                "mode_code": warmup_type.upper(),
                "user_id": obs_log.short_user_id(user_id),
                "attempt_id": attempt_id,
                "status": "timeout",
                "total_ms": total_ms,
                "error_code": "TIMEOUT_504",
                "error_msg": f"Exceeded {_analysis_timeout_s()}s",
            }
        )
        raise HTTPException(
            status_code=504,
            detail="本次分析超时了，请稍后重试；本次分析凭证已释放，不会重复扣减能量。",
            headers={"X-Trace-Id": trace_id},
        ) from None
    except Exception as exc:
        if attempt_id and run_marker["started"]:
            db.mark_analysis_result_failed(
                attempt_id, "warmup", user_id, type(exc).__name__, str(exc)[:240]
            )
        if isinstance(exc, (ApiError, HTTPException)):
            raise
        total_ms = int(round((time.perf_counter() - t0) * 1000))
        obs_log.log_event(
            "analysis_error",
            level="error",
            task_type="warmup",
            mode_code=warmup_type.upper(),
            user_id=obs_log.short_user_id(user_id),
            attempt_id=attempt_id,
            total_ms=total_ms,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        db.record_analysis_log(
            {
                "trace_id": trace_id,
                "task_type": "warmup",
                "mode_code": warmup_type.upper(),
                "user_id": obs_log.short_user_id(user_id),
                "attempt_id": attempt_id,
                "status": "error",
                "total_ms": total_ms,
                "error_code": type(exc).__name__,
                "error_msg": str(exc)[:240],
            }
        )
        raise
    finally:
        obs_log.reset_trace_id(tok)


@app.post("/api/practice/analyze")
async def analyze_practice(
    request: Request,
    response: Response,
    audio: UploadFile = File(...),
    practice_type: str = Form("M07"),
    payload_json: str = Form("{}"),
    events_json: str = Form("{}"),
    warmup_type: str | None = Form(None),
    warmup_metrics_json: str | None = Form(None),
    acoustics_json: str | None = Form(None),
    attempt_id: str | None = Form(None),
    user_id: str = Depends(_require_active_user_id),
):
    payload = _parse_json_form(payload_json, {})
    events = _parse_json_form(events_json, {})
    warmup_metrics = _parse_json_form(warmup_metrics_json, None)
    precomputed_acoustics = _parse_json_form(acoustics_json, None)

    enforce_attempt = not (
        llm_guard.is_sandbox_user(user_id) or _test_mode_bypass(request)
    )
    replayed = _prior_analysis_or_raise(
        attempt_id, "practice", user_id, enforce_attempt=enforce_attempt
    )
    trace_id = obs_log.new_trace_id()
    response.headers["X-Trace-Id"] = trace_id
    t0 = time.perf_counter()
    tok = obs_log.set_trace_id(trace_id)

    if replayed is not None:
        obs_log.reset_trace_id(tok)
        response.headers["X-Analysis-Replay"] = "1"
        return replayed

    run_marker = {"started": False}

    async def _run_practice() -> dict[str, Any]:
        async with llm_guard.analysis_guard(
            user_id, attempt_id, "practice", enforce_attempt=enforce_attempt
        ):
            if attempt_id:
                db.mark_analysis_result_running(attempt_id, "practice", user_id)
                run_marker["started"] = True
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
                    attempt_id=attempt_id,
                    precomputed_acoustics=precomputed_acoustics,
                )

    try:
        result = await asyncio.wait_for(_run_practice(), timeout=_analysis_timeout_s())
        if attempt_id and run_marker["started"]:
            db.save_analysis_result(attempt_id, "practice", user_id, result)
        return result
    except asyncio.TimeoutError:
        total_ms = int(round((time.perf_counter() - t0) * 1000))
        if attempt_id and run_marker["started"]:
            db.mark_analysis_result_failed(
                attempt_id, "practice", user_id, "TIMEOUT_504", f"Exceeded {_analysis_timeout_s()}s"
            )
        obs_log.log_event(
            "analysis_timeout",
            level="error",
            task_type="practice",
            mode_code=practice_type.upper(),
            user_id=obs_log.short_user_id(user_id),
            attempt_id=attempt_id,
            total_ms=total_ms,
        )
        db.record_analysis_log(
            {
                "trace_id": trace_id,
                "task_type": "practice",
                "mode_code": practice_type.upper(),
                "user_id": obs_log.short_user_id(user_id),
                "attempt_id": attempt_id,
                "status": "timeout",
                "total_ms": total_ms,
                "error_code": "TIMEOUT_504",
                "error_msg": f"Exceeded {_analysis_timeout_s()}s",
            }
        )
        raise HTTPException(
            status_code=504,
            detail="本次分析超时了，请稍后重试；本次分析凭证已释放，不会重复扣减能量。",
            headers={"X-Trace-Id": trace_id},
        ) from None
    except Exception as exc:
        if attempt_id and run_marker["started"]:
            db.mark_analysis_result_failed(
                attempt_id, "practice", user_id, type(exc).__name__, str(exc)[:240]
            )
        if isinstance(exc, (ApiError, HTTPException)):
            raise
        total_ms = int(round((time.perf_counter() - t0) * 1000))
        obs_log.log_event(
            "analysis_error",
            level="error",
            task_type="practice",
            mode_code=practice_type.upper(),
            user_id=obs_log.short_user_id(user_id),
            attempt_id=attempt_id,
            total_ms=total_ms,
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        db.record_analysis_log(
            {
                "trace_id": trace_id,
                "task_type": "practice",
                "mode_code": practice_type.upper(),
                "user_id": obs_log.short_user_id(user_id),
                "attempt_id": attempt_id,
                "status": "error",
                "total_ms": total_ms,
                "error_code": type(exc).__name__,
                "error_msg": str(exc)[:240],
            }
        )
        raise
    finally:
        obs_log.reset_trace_id(tok)


@app.post("/api/sessions/{session_id}/reflect")
async def reflect_session(
    session_id: str,
    body: ReflectionRequest,
    user_id: str = Depends(_require_active_user_id),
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
    updated = db.save_reflection(
        session_id, body.reflection_good, body.reflection_next_focus, user_id=user_id
    )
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
async def weekly_report(refresh: bool = False, user_id: str = Depends(_require_active_user_id)):
    if refresh:
        auth.enforce_rate(
            f"weekly-refresh:{user_id}", 1, 600, "周报更新太频繁，请 10 分钟后再试。"
        )
    return await evaluator.build_weekly_report(force_refresh=refresh, user_id=user_id)


@app.get("/api/sessions")
async def list_sessions(limit: int = 14, user_id: str = Depends(_require_active_user_id)):
    return {"sessions": db.list_recent_sessions(limit=limit, user_id=user_id)}


# =========================================================================
# TEST MODE API ROUTES (External Test Workbench — zero impact on user UI)
# =========================================================================


@app.get("/api/test/catalog")
async def test_catalog(
    user_id: str = Depends(_require_active_user_id),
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
    user_id: str = Depends(_require_active_user_id),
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
    user_id: str = Depends(_require_active_user_id),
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


# =========================================================================
# ADMIN API ROUTES (session must belong to an account with role='admin')
# =========================================================================


@app.get("/api/admin/overview")
async def admin_overview(_admin: dict[str, Any] = Depends(_require_admin)):
    return auth.admin_overview()


@app.get("/api/admin/logs")
async def admin_analysis_logs(
    limit: int = 40, _admin: dict[str, Any] = Depends(_require_admin)
):
    return {"logs": db.list_analysis_logs(limit=limit)}


@app.post("/api/admin/network-probe")
async def admin_network_probe(_admin: dict[str, Any] = Depends(_require_admin)):
    """Measure live TCP/TLS/upload/TTFB latency from this server to upstream AI endpoints."""
    return await ai_clients.probe_asr_network()


@app.post("/api/admin/invite/rotate")
async def admin_invite_rotate(
    body: AdminInviteRequest | None = None,
    _admin: dict[str, Any] = Depends(_require_admin),
):
    return auth.admin_rotate_invite(body.expires_in_days if body else None)


@app.post("/api/admin/settings")
async def admin_settings(
    body: AdminSettingsRequest,
    _admin: dict[str, Any] = Depends(_require_admin),
):
    return auth.admin_update_settings(
        signup_open=body.signup_open,
        invite_expires_in_days=body.invite_expires_in_days,
        asr_engine=body.asr_engine,
    )


@app.post("/api/admin/accounts/{account_id}/approve")
async def admin_account_approve(
    account_id: str, _admin: dict[str, Any] = Depends(_require_admin)
):
    return auth.admin_approve_account(account_id)


@app.post("/api/admin/accounts/{account_id}/reject")
async def admin_account_reject(
    account_id: str, _admin: dict[str, Any] = Depends(_require_admin)
):
    return auth.admin_reject_account(account_id)


@app.post("/api/admin/accounts/{account_id}/disable")
async def admin_account_disable(
    account_id: str, _admin: dict[str, Any] = Depends(_require_admin)
):
    return auth.admin_disable_account(account_id)


@app.post("/api/admin/accounts/{account_id}/enable")
async def admin_account_enable(
    account_id: str, _admin: dict[str, Any] = Depends(_require_admin)
):
    return auth.admin_enable_account(account_id)


@app.post("/api/admin/accounts/{account_id}/revoke-sessions")
async def admin_account_revoke_sessions(
    account_id: str, _admin: dict[str, Any] = Depends(_require_admin)
):
    return auth.admin_revoke_sessions(account_id)


@app.post("/api/admin/diagnostics")
async def admin_diagnostics(request: Request):
    """Phase 0 deployment probe gated by X-Admin-Token (never leaks secrets)."""
    expected = auth._admin_token_value()
    if not expected:
        raise ApiError("管理员二步验证尚未配置。", 503, "ADMIN_TOKEN_UNCONFIGURED")
    supplied = (request.headers.get("x-admin-token") or "").strip()
    if not supplied or not hmac.compare_digest(expected, supplied):
        raise ApiError("无权限访问诊断接口。", 403, "ADMIN_REQUIRED")

    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
    except Exception:
        body = {}

    report: dict[str, Any] = {
        "ok": True,
        "runtime": {
            "python": sys.version.split()[0],
            "dsp_engine": "pure-python-stdlib",
            "env": os.getenv("ITALK_ENV", ""),
            "db_backend": "pg" if db.is_pg_backend() else "sqlite",
            "clip_storage": "blob" if storage.is_blob_storage() else "local",
            "admin_jz_bootstrap": auth._local_admin_bootstrap_enabled(),
        },
    }

    if db.is_pg_backend():
        t0 = time.monotonic()
        try:
            pg_status = pg_client.health_check()
            pg_status["latency_ms"] = int((time.monotonic() - t0) * 1000)
            report["pg"] = pg_status
        except Exception as exc:
            report["ok"] = False
            report["pg"] = {"ok": False, "error": str(exc)[:180]}
    else:
        report["pg"] = {"ok": True, "mode": "sqlite_local"}

    if storage.is_blob_storage():
        t0 = time.monotonic()
        probe_key = f"diag_{uuid.uuid4().hex[:10]}.wav"
        probe_bytes = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * 28
        try:
            storage.save_clip(probe_key, probe_bytes)
            read_back = storage.read_clip_bytes(probe_key)
            storage.delete_clip(probe_key)
            matched = read_back == probe_bytes
            report["blob"] = {
                "ok": matched,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "roundtrip_bytes": len(read_back) if read_back is not None else 0,
            }
            if not matched:
                report["ok"] = False
        except Exception as exc:
            report["ok"] = False
            report["blob"] = {"ok": False, "error": str(exc)[:180]}
    else:
        report["blob"] = {"ok": True, "mode": "local_disk"}

    model_status = ai_clients.get_model_status()
    import httpx as _httpx

    reachability: dict[str, Any] = {}
    for label, base_url in (
        ("omni", ai_clients.ms.omni.base_url),
        ("text", ai_clients.ms.text.base_url),
    ):
        t0 = time.monotonic()
        try:
            with _httpx.Client(timeout=8.0) as client:
                resp = client.get(base_url.rstrip("/"))
            reachability[label] = {
                "reachable": True,
                "http_status": resp.status_code,
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as exc:
            reachability[label] = {"reachable": False, "error": str(exc)[:120]}
    report["models"] = {
        "asr_engine": model_status["asr"]["active_engine"],
        "omni_model": model_status["omni"]["model"],
        "text_model": model_status["text"]["model"],
        "reachability": reachability,
    }

    mail_report: dict[str, Any] = {"transport": mailer.active_transport()}
    test_email = str(body.get("test_email") or "").strip()
    if test_email:
        try:
            mailer.send_verification_code(test_email, "000000", "signup")
            mail_report["test_send"] = {"ok": True, "to": test_email}
        except ApiError as exc:
            report["ok"] = False
            mail_report["test_send"] = {"ok": False, "code": exc.code, "detail": exc.detail}
    report["mailer"] = mail_report
    return report
