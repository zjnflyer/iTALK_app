"""PostgreSQL Data API + RPC implementation of iTALK auth & trial management.

Invoked only when ``db.is_pg_backend()`` is True. Reuses pure validation,
hashing, cookie, and challenge helpers from ``auth.py``.
"""

from __future__ import annotations

import hmac
import json
import math
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from . import auth as _auth
from . import mailer, pg_client
from .errors import ApiError


def _seat_map_for_accounts(account_ids: list[str] | None = None) -> dict[str, int]:
    params: dict[str, str] = {"account_id": "not.is.null", "select": "seat_no,account_id"}
    rows = pg_client.select("trial_seats", params) or []
    mapping = {str(r["account_id"]): int(r["seat_no"]) for r in rows if r.get("account_id")}
    if account_ids is None:
        return mapping
    wanted = set(account_ids)
    return {k: v for k, v in mapping.items() if k in wanted}


def _attach_seat(account: dict[str, Any] | None) -> dict[str, Any] | None:
    if not account:
        return None
    seat_row = pg_client.select(
        "trial_seats",
        {"account_id": f"eq.{account['id']}", "select": "seat_no"},
        single=True,
    )
    out = dict(account)
    out["seat_no"] = int(seat_row["seat_no"]) if seat_row and seat_row.get("seat_no") is not None else None
    return out


def _trial_config_row() -> dict[str, Any]:
    row = pg_client.select("trial_config", {"id": "eq.1"}, single=True)
    if row is None:
        pg_client.upsert("trial_config", {"id": 1, "signup_open": 0}, on_conflict="id", ignore_duplicates=True)
        row = pg_client.select("trial_config", {"id": "eq.1"}, single=True) or {"id": 1, "signup_open": 0}
    return dict(row)


def _seats_taken() -> int:
    return pg_client.count("trial_seats", {"account_id": "not.is.null"})


def _guest_available(device_hash: str | None) -> bool:
    if not device_hash:
        return True
    row = pg_client.select(
        "guest_trials",
        {"device_hash": f"eq.{device_hash}", "select": "device_hash"},
        single=True,
    )
    return row is None


def _audit(account_id: str | None, kind: str, ip_hash: str | None, meta: dict[str, Any] | None = None) -> None:
    pg_client.insert(
        "audit_events",
        {
            "account_id": account_id,
            "kind": kind,
            "ip_hash": ip_hash,
            "meta": json.dumps(meta or {}, ensure_ascii=False),
            "created_at": _auth.iso(),
        },
    )


def get_rate_count(bucket: str, window_seconds: int) -> tuple[int, int]:
    start, retry = _auth._window(window_seconds)
    row = pg_client.select("rate_limits", {"bucket": f"eq.{bucket}"}, single=True)
    if row and row.get("window_start") == start:
        return int(row.get("count") or 0), retry
    return 0, retry


def bump_rate(bucket: str, window_seconds: int) -> tuple[int, int]:
    start, retry = _auth._window(window_seconds)
    count = pg_client.rpc("rpc_bump_rate_limit", {"p_bucket": bucket, "p_window_start": start})
    return int(count or 1), retry


def clear_rate(bucket: str) -> None:
    pg_client.delete("rate_limits", {"bucket": f"eq.{bucket}"})


def expire_stale_pending() -> None:
    cutoff = _auth.iso(_auth.utc_now() - timedelta(hours=_auth.PENDING_REVIEW_TTL_HOURS))
    pg_client.rpc("rpc_expire_stale_pending", {"p_cutoff": cutoff, "p_now": _auth.iso()})


def get_trial_status(device_hash: str | None = None) -> dict[str, Any]:
    expire_stale_pending()
    cfg = _trial_config_row()
    taken = _seats_taken()
    remaining = max(0, _auth.SEAT_LIMIT - taken)
    return {
        "seat_limit": _auth.SEAT_LIMIT,
        "seats_taken": taken,
        "seats_remaining": remaining,
        "signup_open": bool(cfg.get("signup_open")) and remaining > 0,
        "invite_expires_at": cfg.get("invite_expires_at"),
        "guest_available": _guest_available(device_hash),
    }


def get_account(account_id: str) -> dict[str, Any] | None:
    row = pg_client.select("accounts", {"id": f"eq.{account_id}"}, single=True)
    return _attach_seat(row)


def find_account(identifier: str) -> dict[str, Any] | None:
    ident = (identifier or "").strip()
    if not ident:
        return None
    if "@" in ident:
        try:
            _, canon = _auth.canonicalize_email(ident)
        except ApiError:
            return None
        row = pg_client.select("accounts", {"email_canonical": f"eq.{canon}"}, single=True)
        return _attach_seat(row)
    row = pg_client.select("accounts", {"username": f"eq.{ident.upper()}"}, single=True)
    if row is None:
        row = pg_client.select("accounts", {"username": f"ilike.{ident}"}, single=True)
    return _attach_seat(row)


def issue_otp(email_canonical: str, purpose: str) -> str:
    import secrets

    code = f"{secrets.randbelow(1_000_000):06d}"
    now = _auth.utc_now()
    pg_client.rpc(
        "rpc_issue_otp",
        {
            "p_id": uuid.uuid4().hex,
            "p_email_canonical": email_canonical,
            "p_purpose": purpose,
            "p_code_hash": _auth.hash_otp(email_canonical, purpose, code),
            "p_expires_at": _auth.iso(now + timedelta(seconds=_auth.OTP_TTL_SECONDS)),
            "p_now": _auth.iso(now),
        },
    )
    return code


def _validate_invite_pg(invite_code: str) -> dict[str, Any]:
    cfg = _trial_config_row()
    if not cfg.get("signup_open"):
        raise ApiError("本轮试用报名暂未开放。", 403, "SIGNUP_CLOSED")
    if not cfg.get("invite_code_hash") or not hmac.compare_digest(
        str(cfg["invite_code_hash"]), _auth.hash_invite(invite_code)
    ):
        raise ApiError("邀请码不正确，请核对后重试。", 403, "INVITE_INVALID")
    expires = cfg.get("invite_expires_at")
    if expires and str(expires) <= _auth.iso():
        raise ApiError("邀请码已过期，请联系管理员获取新的邀请码。", 403, "INVITE_EXPIRED")
    return cfg


def request_signup_code(email: str, invite_code: str, ip_hash: str, device_hash: str) -> dict[str, Any]:
    clean_email, canon = _auth.canonicalize_email(email)
    _validate_invite_pg(invite_code)
    if _seats_taken() >= _auth.SEAT_LIMIT:
        raise ApiError("本轮 20 个试用名额已满，感谢关注！", 409, "SEAT_FULL")
    if pg_client.select("accounts", {"email_canonical": f"eq.{canon}", "select": "id"}, single=True):
        raise ApiError("该邮箱已注册，请直接登录；忘记手势可用邮箱验证码找回。", 409, "EMAIL_TAKEN")
    if device_hash and pg_client.select(
        "accounts",
        {"signup_device_hash": f"eq.{device_hash}", "status": "neq.disabled", "select": "id"},
        single=True,
    ):
        raise ApiError("这台设备已领取过试用名额，请直接登录。", 409, "DEVICE_USED")

    _auth.enforce_rate(f"signup-otp:email:{canon}", 5, 3600, "验证码请求过于频繁，请 1 小时后再试。")
    _auth.enforce_rate(f"signup-otp:ip:{ip_hash}", 10, 3600, "验证码请求过于频繁，请稍后再试。")
    count, retry = _auth.get_rate_count(f"signup-cooldown:{canon}", _auth.OTP_RESEND_COOLDOWN_S)
    if count > 0:
        raise ApiError(f"验证码发送太频繁，请 {retry} 秒后再试。", 429, "RATE_LIMITED", retry_after=retry)

    code = issue_otp(canon, "signup")
    mailer.send_verification_code(clean_email, code, "signup")
    bump_rate(f"signup-cooldown:{canon}", _auth.OTP_RESEND_COOLDOWN_S)
    out: dict[str, Any] = {"ok": True, "resend_after_s": _auth.OTP_RESEND_COOLDOWN_S}
    if mailer.dev_echo_enabled():
        out["dev_code"] = code
    return out


def redeem_signup(
    email: str,
    invite_code: str,
    code: str,
    gesture: Any,
    ip_hash: str,
    device_hash: str,
    ua_hash: str = "",
) -> dict[str, Any]:
    clean_email, canon = _auth.canonicalize_email(email)
    gesture_hash, gesture_salt = _auth.make_gesture_credentials(gesture)
    now = _auth.utc_now()
    now_s = _auth.iso(now)
    account_id = uuid.uuid4().hex
    _auth.enforce_rate(f"signup-verify:ip:{ip_hash}", 20, 600, "注册验证提交过于频繁，请稍后再试。")

    res = pg_client.rpc(
        "rpc_redeem_signup",
        {
            "p_account_id": account_id,
            "p_email": clean_email,
            "p_email_canonical": canon,
            "p_invite_hash": _auth.hash_invite(invite_code),
            "p_otp_code_hash": _auth.hash_otp(canon, "signup", code),
            "p_gesture_hash": gesture_hash,
            "p_gesture_salt": gesture_salt,
            "p_device_hash": device_hash or "",
            "p_ip_hash": ip_hash,
            "p_ua_hash": ua_hash,
            "p_review_shared_ip": _auth._truthy("ITALK_REVIEW_ON_SHARED_IP", "1"),
            "p_now": now_s,
            "p_cutoff_24h": _auth.iso(now - timedelta(hours=24)),
            "p_today": date.today().isoformat(),
            "p_otp_max_attempts": _auth.OTP_MAX_ATTEMPTS,
        },
    )
    if not isinstance(res, dict) or not res.get("ok"):
        err = (res or {}).get("code", "OTP_INVALID")
        if err == "SIGNUP_CLOSED":
            raise ApiError("本轮试用报名暂未开放。", 403, "SIGNUP_CLOSED")
        if err == "INVITE_INVALID":
            raise ApiError("邀请码不正确，请核对后重试。", 403, "INVITE_INVALID")
        if err == "INVITE_EXPIRED":
            raise ApiError("邀请码已过期，请联系管理员获取新的邀请码。", 403, "INVITE_EXPIRED")
        if err == "EMAIL_TAKEN":
            raise ApiError("该邮箱已注册，请直接登录。", 409, "EMAIL_TAKEN")
        if err == "DEVICE_USED":
            raise ApiError("这台设备已领取过试用名额，请直接登录。", 409, "DEVICE_USED")
        if err == "SEAT_FULL":
            raise ApiError("本轮 20 个试用名额已满，感谢关注！", 409, "SEAT_FULL")
        raise _auth._otp_error(err)

    account = get_account(account_id)
    assert account is not None
    return account


def _login_guard_status(guard_key: str) -> tuple[bool, int]:
    now = _auth.utc_now()
    now_s = _auth.iso(now)
    row = pg_client.select("login_guards", {"guard_key": f"eq.{guard_key}"}, single=True)
    if row is None:
        return False, 0
    locked_until = row.get("locked_until")
    if locked_until and str(locked_until) > now_s:
        try:
            retry = int(math.ceil((datetime.fromisoformat(str(locked_until)) - now).total_seconds()))
        except ValueError:
            retry = _auth.LOGIN_LOCK_SECONDS
        return True, max(1, retry)
    if not locked_until:
        return False, 0
    pg_client.delete("login_guards", {"guard_key": f"eq.{guard_key}"})
    return False, 0


def _record_login_failure(guard_key: str) -> tuple[bool, int]:
    now = _auth.utc_now()
    now_s = _auth.iso(now)
    locked_until = _auth.iso(now + timedelta(seconds=_auth.LOGIN_LOCK_SECONDS))
    res = pg_client.rpc(
        "rpc_record_login_failure",
        {
            "p_guard_key": guard_key,
            "p_now": now_s,
            "p_locked_until": locked_until,
            "p_max_failures": _auth.LOGIN_MAX_FAILURES,
        },
    )
    if isinstance(res, dict) and res.get("locked"):
        lu = res.get("locked_until")
        try:
            retry = int(math.ceil((datetime.fromisoformat(str(lu)) - now).total_seconds())) if lu else _auth.LOGIN_LOCK_SECONDS
        except ValueError:
            retry = _auth.LOGIN_LOCK_SECONDS
        return True, max(1, retry)
    return False, 0


def _clear_login_guard(guard_key: str) -> None:
    pg_client.delete("login_guards", {"guard_key": f"eq.{guard_key}"})


def mark_last_login(account_id: str) -> None:
    pg_client.update("accounts", {"last_login_at": _auth.iso()}, {"id": f"eq.{account_id}"})


def reset_gesture_via_code(email: str, code: str, gesture: Any, ip_hash: str) -> dict[str, Any]:
    _, canon = _auth.canonicalize_email(email)
    gesture_hash, gesture_salt = _auth.make_gesture_credentials(gesture)
    _auth.enforce_rate(f"reset-verify:ip:{ip_hash}", 15, 600, "验证码校验过于频繁，请稍后再试。")
    res = pg_client.rpc(
        "rpc_reset_gesture",
        {
            "p_email_canonical": canon,
            "p_otp_code_hash": _auth.hash_otp(canon, "reset", code),
            "p_gesture_hash": gesture_hash,
            "p_gesture_salt": gesture_salt,
            "p_now": _auth.iso(),
            "p_ip_hash": ip_hash,
            "p_otp_max_attempts": _auth.OTP_MAX_ATTEMPTS,
        },
    )
    if not isinstance(res, dict) or not res.get("ok"):
        err = (res or {}).get("code", "OTP_INVALID")
        if err == "OTP_INVALID_GENERIC":
            raise ApiError("邮箱或验证码不正确，请重新获取验证码。", 400, "OTP_INVALID")
        raise _auth._otp_error(err)
    account = get_account(str(res["account_id"]))
    assert account is not None
    return account


def create_session(account_id: str, ip_hash: str = "") -> tuple[str, str]:
    import secrets

    token = secrets.token_urlsafe(32)
    now = _auth.utc_now()
    ttl_days = max(1, _auth._env_int("ITALK_SESSION_TTL_DAYS", 30))
    expires = _auth.iso(now + timedelta(days=ttl_days))
    pg_client.insert(
        "auth_sessions",
        {
            "token_hash": _auth.hash_session_token(token),
            "account_id": account_id,
            "created_at": _auth.iso(now),
            "expires_at": expires,
            "last_seen_at": _auth.iso(now),
            "ip_hash": ip_hash,
        },
    )
    return token, expires


def get_session_account(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    sess = pg_client.select(
        "auth_sessions",
        {
            "token_hash": f"eq.{_auth.hash_session_token(token)}",
            "revoked_at": "is.null",
            "expires_at": f"gt.{_auth.iso()}",
            "select": "account_id",
        },
        single=True,
    )
    if not sess:
        return None
    acct = get_account(str(sess["account_id"]))
    if not acct or acct.get("status") == "disabled":
        return None
    return acct


def touch_session(token: str | None) -> None:
    if not token:
        return
    pg_client.update(
        "auth_sessions",
        {"last_seen_at": _auth.iso()},
        {"token_hash": f"eq.{_auth.hash_session_token(token)}"},
    )


def revoke_session(token: str | None) -> None:
    if not token:
        return
    pg_client.update(
        "auth_sessions",
        {"revoked_at": _auth.iso()},
        {"token_hash": f"eq.{_auth.hash_session_token(token)}", "revoked_at": "is.null"},
    )


def revoke_all_sessions(account_id: str) -> None:
    pg_client.update(
        "auth_sessions",
        {"revoked_at": _auth.iso()},
        {"account_id": f"eq.{account_id}", "revoked_at": "is.null"},
    )


def guest_status(device_hash: str | None) -> dict[str, Any]:
    return {"available": _guest_available(device_hash), "trial": get_trial_status(device_hash)}


def start_guest(device_hash: str, ip_hash: str) -> dict[str, Any]:
    if not device_hash:
        raise ApiError("缺少设备标识，请刷新页面后重试。", 400, "DEVICE_MISSING")
    max_per_ip = max(1, _auth._env_int("ITALK_GUEST_MAX_PER_IP_DAY", 5))
    count, retry = bump_rate(f"guest-ip:{ip_hash}", 86400)
    if count > max_per_ip:
        raise ApiError("今日游客试玩次数已达上限，请领取试用名额后继续。", 429, "RATE_LIMITED", retry_after=retry)
    if not _guest_available(device_hash):
        raise ApiError("本次游客试玩已使用过了，请领取试用名额继续练习。", 409, "GUEST_USED")
    try:
        pg_client.insert(
            "guest_trials",
            {"device_hash": device_hash, "ip_hash": ip_hash, "created_at": _auth.iso()},
        )
    except pg_client.PgApiError as exc:
        if exc.status_code == 409:
            raise ApiError("本次游客试玩已使用过了，请领取试用名额继续练习。", 409, "GUEST_USED") from exc
        raise
    return {"started": True, "guest_trial_id": device_hash[:16]}


def complete_guest(device_hash: str) -> None:
    pg_client.update(
        "guest_trials",
        {"completed_at": _auth.iso()},
        {"device_hash": f"eq.{device_hash}", "completed_at": "is.null"},
    )


def ensure_admin_jz(is_production: bool) -> None:
    z_hash, z_salt = _auth.make_gesture_credentials(_auth.ADMIN_Z_GESTURE)
    pg_client.rpc(
        "rpc_ensure_admin_jz",
        {
            "p_account_id": uuid.uuid4().hex,
            "p_username": _auth.ADMIN_USERNAME,
            "p_email": _auth.ADMIN_EMAIL,
            "p_gesture_hash": z_hash,
            "p_gesture_salt": z_salt,
            "p_now": _auth.iso(),
            "p_today": date.today().isoformat(),
            "p_is_production": is_production,
        },
    )


def admin_overview() -> dict[str, Any]:
    expire_stale_pending()
    cfg = _trial_config_row()
    rows = pg_client.select(
        "accounts",
        {
            "select": "id,email,username,role,status,flags,created_at,last_login_at",
            "order": "created_at.asc",
        },
    ) or []
    seat_rows = pg_client.select(
        "trial_seats",
        {"select": "seat_no,account_id,assigned_at", "order": "seat_no.asc"},
    ) or []
    acct_by_id = {str(a["id"]): a for a in rows}
    seat_by_acct = {str(s["account_id"]): int(s["seat_no"]) for s in seat_rows if s.get("account_id")}

    accounts: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        try:
            item["flags"] = json.loads(item.get("flags") or "{}") if isinstance(item.get("flags"), str) else (item.get("flags") or {})
        except (TypeError, json.JSONDecodeError):
            item["flags"] = {}
        item["seat_no"] = seat_by_acct.get(str(item["id"]))
        accounts.append(item)
    accounts.sort(key=lambda a: (1 if a.get("role") == "admin" else 0, str(a.get("created_at") or "")))

    seats: list[dict[str, Any]] = []
    for s in seat_rows:
        acct = acct_by_id.get(str(s.get("account_id"))) if s.get("account_id") else None
        seats.append(
            {
                "seat_no": int(s["seat_no"]),
                "account_id": s.get("account_id"),
                "assigned_at": s.get("assigned_at"),
                "email": acct.get("email") if acct else None,
                "status": acct.get("status") if acct else None,
                "role": acct.get("role") if acct else None,
            }
        )

    day = _auth._today_shanghai()
    usage = pg_client.select("llm_usage_daily", {"day": f"eq.{day}"}, single=True)
    if not usage:
        usage = {
            "day": day,
            "analyses_started": 0,
            "analyses_completed": 0,
            "model_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }
    from . import ai_clients

    return {
        "trial": get_trial_status(),
        "asr": ai_clients.get_asr_switch_status(),
        "accounts": accounts,
        "seats": seats,
        "pending_count": sum(1 for a in accounts if a.get("status") == "pending_review"),
        "usage_today": usage,
        "invite_expires_at": cfg.get("invite_expires_at"),
    }


def admin_rotate_invite(expires_in_days: int | None = None) -> dict[str, Any]:
    code = _auth.generate_invite_code()
    now = _auth.utc_now()
    expires_at = _auth.iso(now + timedelta(days=int(expires_in_days))) if expires_in_days else None
    pg_client.update(
        "trial_config",
        {
            "invite_code_hash": _auth.hash_invite(code),
            "invite_expires_at": expires_at,
            "signup_open": 1,
            "updated_at": _auth.iso(now),
        },
        {"id": "eq.1"},
    )
    _audit(None, "invite_rotate", None, {"expires_at": expires_at})
    return {"ok": True, "invite_code": code, "expires_at": expires_at, "trial": get_trial_status()}


def admin_update_settings(
    signup_open: bool | None = None,
    invite_expires_in_days: int | None = None,
    asr_engine: str | None = None,
) -> dict[str, Any]:
    from . import ai_clients

    updates: dict[str, Any] = {}
    if signup_open is not None:
        updates["signup_open"] = 1 if signup_open else 0
    if invite_expires_in_days is not None:
        days = int(invite_expires_in_days)
        updates["invite_expires_at"] = _auth.iso(_auth.utc_now() + timedelta(days=days)) if days > 0 else None
    if asr_engine is not None:
        updates["asr_engine"] = asr_engine
    if updates:
        updates["updated_at"] = _auth.iso()
        pg_client.update("trial_config", updates, {"id": "eq.1"})
        _audit(
            None,
            "asr_engine_changed" if asr_engine is not None else "trial_settings",
            None,
            {
                "signup_open": signup_open,
                "invite_expires_in_days": invite_expires_in_days,
                "asr_engine": asr_engine,
            },
        )
    if asr_engine is not None:
        db.invalidate_asr_engine_cache()
    return {
        "ok": True,
        "trial": get_trial_status(),
        "asr": ai_clients.get_asr_switch_status(),
    }


def _admin_action(action: str, account_id: str) -> dict[str, Any]:
    res = pg_client.rpc(
        "rpc_admin_account_action",
        {"p_action": action, "p_account_id": account_id, "p_now": _auth.iso()},
    )
    if not isinstance(res, dict) or not res.get("ok"):
        code = (res or {}).get("code", "ACCOUNT_NOT_FOUND")
        if code == "ACCOUNT_NOT_FOUND":
            raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
        if code == "NOT_PENDING":
            raise ApiError("该账号不在待审核状态。", 400, "NOT_PENDING")
        if code == "CANNOT_DISABLE_ADMIN":
            raise ApiError("不能停用管理员账号。", 400, "CANNOT_DISABLE_ADMIN")
        if code == "SEAT_FULL":
            raise ApiError("当前没有空余席位，无法启用该账号。", 409, "SEAT_FULL")
        raise ApiError("操作失败，请稍后重试。", 400, code)
    acct = get_account(account_id)
    assert acct is not None
    return {"ok": True, "account": _auth.public_account(acct), "trial": get_trial_status()}


def admin_approve_account(account_id: str) -> dict[str, Any]:
    return _admin_action("approve", account_id)


def admin_reject_account(account_id: str) -> dict[str, Any]:
    return _admin_action("reject", account_id)


def admin_disable_account(account_id: str) -> dict[str, Any]:
    return _admin_action("disable", account_id)


def admin_enable_account(account_id: str) -> dict[str, Any]:
    return _admin_action("enable", account_id)


def admin_revoke_sessions(account_id: str) -> dict[str, Any]:
    if get_account(account_id) is None:
        raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
    revoke_all_sessions(account_id)
    return {"ok": True}
