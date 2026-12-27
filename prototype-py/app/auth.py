"""iTALK user system: accounts, 9-grid gesture auth, email OTP, sessions, trial seats.

Design notes
------------
* Accounts are identified by e-mail (or ``ADMIN_JZ`` username for the seeded admin).
* There is **no text password**: a gesture pattern (>= 4 distinct dots on a 3x3
  grid) is hashed with PBKDF2-HMAC-SHA256 and verified server-side.
* E-mail OTP is used for sign-up, and for resetting a forgotten gesture.
* Trial seats are pre-seeded rows 1..20; claiming is atomic inside one SQLite
  transaction (``BEGIN IMMEDIATE``).
* Guest trials are tracked per device hash so a browser can only try once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from . import db, mailer
from .errors import ApiError

SESSION_COOKIE = "italk_session"
DEVICE_COOKIE = "italk_device"
DEVICE_COOKIE_MAX_AGE = 180 * 24 * 3600

SEAT_LIMIT = 20
OTP_TTL_SECONDS = 600
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_S = 60
GESTURE_MIN_LEN = 4
GESTURE_MAX_LEN = 9
GESTURE_PBKDF2_ITERATIONS = 200_000
PENDING_REVIEW_TTL_HOURS = 24

# Seeded local admin: fixed username + fixed Z-shaped gesture on the 3x3 grid.
ADMIN_USERNAME = "ADMIN_JZ"
ADMIN_EMAIL = "admin@italk.local"
ADMIN_Z_GESTURE = [1, 2, 3, 5, 7, 8, 9]  # top row -> diagonal -> bottom row
ADMIN_CHALLENGE_TTL_SECONDS = 300

# Login failures: 2 wrong tries -> 60 second lock (applies to gesture + ADMIN_TOKEN).
LOGIN_MAX_FAILURES = 2
LOGIN_LOCK_SECONDS = 60

WEAK_GESTURES = {
    "1234", "4321", "1478", "8741", "7894", "4987",
    "12369", "96321", "14789", "98741", "13579", "97531",
}

# Common disposable / temporary mailbox domains (safety net; invite-gated signup
# is the primary gate).
DISPOSABLE_EMAIL_DOMAINS = {
    "10minutemail.com", "20minutemail.com", "33mail.com", "anonbox.net",
    "burnermail.io", "dispostable.com", "emailondeck.com", "fakeinbox.com",
    "getnada.com", "grr.la", "guerrillamail.com", "guerrillamail.net",
    "maildrop.cc", "mailinator.com", "mailnesia.com", "mintemail.com",
    "sharklasers.com", "spamgourmet.com", "temp-mail.org", "tempail.com",
    "tempmail.com", "tempmail.net", "throwaway.email", "trashmail.com",
    "yopmail.com", "yopmail.net",
}

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_GESTURE_RE = re.compile(r"[1-9]")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _truthy(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, str(default))).strip())
    except (TypeError, ValueError):
        return default


def utc_now() -> datetime:
    """Naive UTC timestamp (stored as ISO-8601, lexicographically comparable)."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def iso(dt: datetime | None = None) -> str:
    return (dt or utc_now()).isoformat(timespec="seconds")


def _secret() -> bytes:
    return (
        os.getenv("ITALK_SECRET_KEY")
        or os.getenv("ITALK_GESTURE_PEPPER")
        or "italk-local-dev-secret-change-me"
    ).encode("utf-8")


def cookie_secure() -> bool:
    if os.getenv("ITALK_ENV", "").strip().lower() == "production":
        return True
    if os.getenv("ITALK_COOKIE_SECURE") is not None:
        return _truthy("ITALK_COOKIE_SECURE")
    return os.getenv("ITALK_PUBLIC_ORIGIN", "").strip().lower().startswith("https://")


def _hmac_hex(scope: str, value: str) -> str:
    return hmac.new(_secret(), f"{scope}\n{value}".encode("utf-8"), hashlib.sha256).hexdigest()


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_device(token: str) -> str:
    return _hmac_hex("device", token or "")


def hash_ip(ip: str | None) -> str:
    env_secret = os.getenv("ITALK_IP_HASH_SECRET")
    secret = env_secret.encode("utf-8") if env_secret else _secret()
    return hmac.new(secret, f"ip\n{(ip or '').strip()}".encode("utf-8"), hashlib.sha256).hexdigest()


def hash_invite(code: str) -> str:
    return _hmac_hex("invite", (code or "").strip())


def hash_otp(email_canonical: str, purpose: str, code: str) -> str:
    return _hmac_hex("otp", f"{purpose}|{email_canonical}|{(code or '').strip()}")


def new_device_token() -> str:
    return secrets.token_urlsafe(24)


def generate_invite_code() -> str:
    return "ITALK-" + secrets.token_urlsafe(9)


# ---------------------------------------------------------------------------
# E-mail + gesture validation
# ---------------------------------------------------------------------------


def canonicalize_email(raw: str) -> tuple[str, str]:
    """Return ``(cleaned_email, canonical_key)`` or raise ApiError(400)."""
    email = (raw or "").strip().lower()
    if not email or len(email) > 254 or not _EMAIL_RE.match(email):
        raise ApiError("请输入正确的邮箱地址。", 400, "EMAIL_INVALID")
    local, _, domain = email.partition("@")
    domain = domain.strip(".")
    if domain in DISPOSABLE_EMAIL_DOMAINS:
        raise ApiError("请使用常用邮箱（不支持临时/一次性邮箱）。", 400, "DISPOSABLE_EMAIL")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
    if not local:
        raise ApiError("请输入正确的邮箱地址。", 400, "EMAIL_INVALID")
    return email, f"{local}@{domain}"


def _gesture_digits(gesture: Any) -> str:
    """Normalise a gesture to a digit string, validating shape & weak patterns."""
    if isinstance(gesture, str):
        seq = [int(x) for x in _GESTURE_RE.findall(gesture)]
    elif isinstance(gesture, (list, tuple)):
        seq = []
        for item in gesture:
            try:
                seq.append(int(item))
            except (TypeError, ValueError):
                raise ApiError("手势格式不正确，请重新绘制。", 400, "GESTURE_INVALID") from None
    else:
        raise ApiError("手势格式不正确，请重新绘制。", 400, "GESTURE_INVALID")

    if any(x < 1 or x > 9 for x in seq):
        raise ApiError("手势格式不正确，请重新绘制。", 400, "GESTURE_INVALID")
    if len(seq) < GESTURE_MIN_LEN or len(seq) > GESTURE_MAX_LEN:
        raise ApiError("手势至少需要连接 4 个圆点。", 400, "GESTURE_INVALID")
    if len(set(seq)) != len(seq):
        raise ApiError("手势不能重复经过同一个点。", 400, "GESTURE_INVALID")
    digits = "".join(str(x) for x in seq)
    if digits in WEAK_GESTURES:
        raise ApiError("这个手势太容易被猜到了，请换一个更复杂的图案。", 400, "GESTURE_WEAK")
    return digits


def _gesture_secret() -> bytes:
    env_secret = os.getenv("ITALK_GESTURE_PEPPER")
    return env_secret.encode("utf-8") if env_secret else _secret()


def make_gesture_credentials(gesture: Any) -> tuple[str, str]:
    """Return ``(gesture_hash_hex, gesture_salt_hex)`` for a raw gesture."""
    digits = _gesture_digits(gesture)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", digits.encode("ascii"), salt + _gesture_secret(), GESTURE_PBKDF2_ITERATIONS
    )
    return digest.hex(), salt.hex()


def verify_gesture_credentials(gesture: Any, salt_hex: str | None, hash_hex: str | None) -> bool:
    if not salt_hex or not hash_hex:
        return False
    try:
        digits = _gesture_digits(gesture)
        salt = bytes.fromhex(salt_hex)
    except (ApiError, ValueError):
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", digits.encode("ascii"), salt + _gesture_secret(), GESTURE_PBKDF2_ITERATIONS
    )
    return hmac.compare_digest(digest.hex(), hash_hex)


# ---------------------------------------------------------------------------
# Fixed-window rate limiting (table ``rate_limits``)
# ---------------------------------------------------------------------------


def _window(seconds: int) -> tuple[str, int]:
    now = time.time()
    start_ts = math.floor(now / seconds) * seconds
    start = datetime.fromtimestamp(start_ts, tz=timezone.utc).replace(tzinfo=None)
    retry = max(1, int(start_ts + seconds - now))
    return iso(start), retry


def get_rate_count(bucket: str, window_seconds: int) -> tuple[int, int]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.get_rate_count(bucket, window_seconds)
    start, retry = _window(window_seconds)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT window_start, count FROM rate_limits WHERE bucket = ?", (bucket,)
        ).fetchone()
        if row and row["window_start"] == start:
            return int(row["count"] or 0), retry
    return 0, retry


def bump_rate(bucket: str, window_seconds: int) -> tuple[int, int]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.bump_rate(bucket, window_seconds)
    start, retry = _window(window_seconds)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT window_start, count FROM rate_limits WHERE bucket = ?", (bucket,)
        ).fetchone()
        if row and row["window_start"] == start:
            count = int(row["count"] or 0) + 1
            conn.execute("UPDATE rate_limits SET count = ? WHERE bucket = ?", (count, bucket))
        else:
            count = 1
            conn.execute(
                "INSERT INTO rate_limits(bucket, window_start, count) VALUES(?, ?, ?) "
                "ON CONFLICT(bucket) DO UPDATE SET window_start = excluded.window_start, count = excluded.count",
                (bucket, start, count),
            )
        conn.commit()
    return count, retry


def clear_rate(bucket: str) -> None:
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.clear_rate(bucket)
        return
    with db.get_conn() as conn:
        conn.execute("DELETE FROM rate_limits WHERE bucket = ?", (bucket,))
        conn.commit()


def enforce_rate(bucket: str, limit: int, window_seconds: int, message: str = "操作太频繁，请稍后再试") -> None:
    count, retry = bump_rate(bucket, window_seconds)
    if count > limit:
        raise ApiError(message, 429, "RATE_LIMITED", retry_after=retry)


def enforce_rate_without_bump(bucket: str, limit: int, window_seconds: int, message: str) -> None:
    count, retry = get_rate_count(bucket, window_seconds)
    if count >= limit:
        raise ApiError(message, 429, "RATE_LIMITED", retry_after=retry)


# ---------------------------------------------------------------------------
# Trial config / seats
# ---------------------------------------------------------------------------


def _trial_config_row(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM trial_config WHERE id = 1").fetchone()
    if row is None:
        conn.execute("INSERT OR IGNORE INTO trial_config(id, signup_open) VALUES(1, 0)")
        row = conn.execute("SELECT * FROM trial_config WHERE id = 1").fetchone()
    return dict(row)


def _seats_taken(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS c FROM trial_seats WHERE account_id IS NOT NULL").fetchone()
    return int(row["c"] or 0)


def _guest_available(conn: sqlite3.Connection, device_hash: str | None) -> bool:
    if not device_hash:
        return True
    row = conn.execute(
        "SELECT 1 FROM guest_trials WHERE device_hash = ? LIMIT 1", (device_hash,)
    ).fetchone()
    return row is None


def expire_stale_pending() -> None:
    """Release pending-review holds that exceeded PENDING_REVIEW_TTL_HOURS."""
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.expire_stale_pending()
        return
    cutoff = iso(utc_now() - timedelta(hours=PENDING_REVIEW_TTL_HOURS))
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id FROM accounts WHERE status = 'pending_review' AND created_at < ?",
            (cutoff,),
        ).fetchall()
        if not rows:
            return
        now_s = iso()
        for row in rows:
            aid = row["id"]
            conn.execute("UPDATE accounts SET status = 'disabled' WHERE id = ?", (aid,))
            conn.execute(
                "UPDATE trial_seats SET account_id = NULL, assigned_at = NULL WHERE account_id = ?",
                (aid,),
            )
            conn.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
                (now_s, aid),
            )
            _audit(conn, aid, "pending_review_timeout", None, {})
        conn.commit()


def get_trial_status(device_hash: str | None = None) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.get_trial_status(device_hash)
    expire_stale_pending()
    with db.get_conn() as conn:
        cfg = _trial_config_row(conn)
        taken = _seats_taken(conn)
        guest_available = _guest_available(conn, device_hash)
    remaining = max(0, SEAT_LIMIT - taken)
    return {
        "seat_limit": SEAT_LIMIT,
        "seats_taken": taken,
        "seats_remaining": remaining,
        "signup_open": bool(cfg.get("signup_open")) and remaining > 0,
        "invite_expires_at": cfg.get("invite_expires_at"),
        "guest_available": guest_available,
    }


def _audit(
    conn: sqlite3.Connection,
    account_id: str | None,
    kind: str,
    ip_hash: str | None,
    meta: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at) VALUES(?,?,?,?,?)",
        (account_id, kind, ip_hash, json.dumps(meta or {}, ensure_ascii=False), iso()),
    )


# ---------------------------------------------------------------------------
# Account shape helpers
# ---------------------------------------------------------------------------


def _account_from_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    flags_raw = d.get("flags") or "{}"
    try:
        flags = json.loads(flags_raw) if isinstance(flags_raw, str) else flags_raw
    except (TypeError, json.JSONDecodeError):
        flags = {}
    return {
        "id": d.get("id"),
        "email": d.get("email"),
        "username": d.get("username"),
        "role": d.get("role") or "user",
        "status": d.get("status") or "active",
        "flags": flags if isinstance(flags, dict) else {},
        "created_at": d.get("created_at"),
        "last_login_at": d.get("last_login_at"),
        "seat_no": d.get("seat_no"),
    }


def public_account(account: dict[str, Any]) -> dict[str, Any]:
    """Safe account projection for API responses (never includes hashes/salts)."""
    flags_raw = account.get("flags")
    if isinstance(flags_raw, str):
        try:
            flags = json.loads(flags_raw or "{}")
        except (TypeError, json.JSONDecodeError):
            flags = {}
    elif isinstance(flags_raw, dict):
        flags = flags_raw
    else:
        flags = {}
    return {
        "id": account.get("id"),
        "email": account.get("email"),
        "username": account.get("username"),
        "role": account.get("role") or "user",
        "status": account.get("status") or "active",
        "seat_no": account.get("seat_no"),
        "flags": flags if isinstance(flags, dict) else {},
        "created_at": account.get("created_at"),
        "last_login_at": account.get("last_login_at"),
    }


def _fetch_account(conn: sqlite3.Connection, where: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(
        f"""
        SELECT a.*, t.seat_no AS seat_no
        FROM accounts a
        LEFT JOIN trial_seats t ON t.account_id = a.id
        WHERE {where}
        LIMIT 1
        """,
        params,
    ).fetchone()
    return dict(row) if row else None


def get_account(account_id: str) -> dict[str, Any] | None:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.get_account(account_id)
    with db.get_conn() as conn:
        return _fetch_account(conn, "a.id = ?", (account_id,))


def find_account(identifier: str) -> dict[str, Any] | None:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.find_account(identifier)
    ident = (identifier or "").strip()
    if not ident:
        return None
    with db.get_conn() as conn:
        if "@" in ident:
            try:
                _, canon = canonicalize_email(ident)
            except ApiError:
                return None
            return _fetch_account(conn, "a.email_canonical = ?", (canon,))
        return _fetch_account(conn, "UPPER(a.username) = ?", (ident.upper(),))


# ---------------------------------------------------------------------------
# E-mail OTP
# ---------------------------------------------------------------------------


def issue_otp(email_canonical: str, purpose: str) -> str:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.issue_otp(email_canonical, purpose)
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = utc_now()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE email_otps SET consumed_at = ? WHERE email_canonical = ? AND purpose = ? AND consumed_at IS NULL",
            (iso(now), email_canonical, purpose),
        )
        conn.execute(
            "INSERT INTO email_otps(id, email_canonical, purpose, code_hash, expires_at, attempts, created_at) "
            "VALUES(?,?,?,?,?,0,?)",
            (
                uuid.uuid4().hex,
                email_canonical,
                purpose,
                hash_otp(email_canonical, purpose, code),
                iso(now + timedelta(seconds=OTP_TTL_SECONDS)),
                iso(now),
            ),
        )
        conn.commit()
    return code


def _verify_otp_in_conn(
    conn: sqlite3.Connection, email_canonical: str, purpose: str, code: str
) -> tuple[bool, str]:
    """Verify latest unused OTP inside an open transaction. Increments attempts on miss."""
    now_s = iso()
    row = conn.execute(
        "SELECT * FROM email_otps WHERE email_canonical = ? AND purpose = ? AND consumed_at IS NULL "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (email_canonical, purpose),
    ).fetchone()
    if row is None:
        return False, "OTP_INVALID"
    if str(row["expires_at"]) <= now_s:
        return False, "OTP_EXPIRED"
    if int(row["attempts"] or 0) >= OTP_MAX_ATTEMPTS:
        return False, "OTP_TOO_MANY"
    if not hmac.compare_digest(row["code_hash"], hash_otp(email_canonical, purpose, code)):
        conn.execute("UPDATE email_otps SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
        return False, "OTP_INVALID"
    conn.execute("UPDATE email_otps SET consumed_at = ? WHERE id = ?", (now_s, row["id"]))
    return True, ""


def _otp_error(code: str) -> ApiError:
    if code == "OTP_EXPIRED":
        return ApiError("验证码已过期，请重新获取。", 400, "OTP_EXPIRED")
    if code == "OTP_TOO_MANY":
        return ApiError("验证码错误次数过多，请重新获取。", 400, "OTP_TOO_MANY")
    return ApiError("验证码不正确，请检查后重试。", 400, "OTP_INVALID")


# ---------------------------------------------------------------------------
# Sign-up / login / gesture reset
# ---------------------------------------------------------------------------


def _validate_invite_conn(conn: sqlite3.Connection, invite_code: str) -> dict[str, Any]:
    cfg = _trial_config_row(conn)
    if not cfg.get("signup_open"):
        raise ApiError("本轮试用报名暂未开放。", 403, "SIGNUP_CLOSED")
    if not cfg.get("invite_code_hash") or not hmac.compare_digest(
        cfg["invite_code_hash"], hash_invite(invite_code)
    ):
        raise ApiError("邀请码不正确，请核对后重试。", 403, "INVITE_INVALID")
    expires = cfg.get("invite_expires_at")
    if expires and str(expires) <= iso():
        raise ApiError("邀请码已过期，请联系管理员获取新的邀请码。", 403, "INVITE_EXPIRED")
    return cfg


def request_signup_code(email: str, invite_code: str, ip_hash: str, device_hash: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.request_signup_code(email, invite_code, ip_hash, device_hash)
    clean_email, canon = canonicalize_email(email)
    db.init_db()
    with db.get_conn() as conn:
        _validate_invite_conn(conn, invite_code)
        if _seats_taken(conn) >= SEAT_LIMIT:
            raise ApiError("本轮 20 个试用名额已满，感谢关注！", 409, "SEAT_FULL")
        if _fetch_account(conn, "a.email_canonical = ?", (canon,)):
            raise ApiError("该邮箱已注册，请直接登录；忘记手势可用邮箱验证码找回。", 409, "EMAIL_TAKEN")
        if device_hash and _fetch_account(
            conn, "a.signup_device_hash = ? AND a.status != 'disabled'", (device_hash,)
        ):
            raise ApiError("这台设备已领取过试用名额，请直接登录。", 409, "DEVICE_USED")

    enforce_rate(f"signup-otp:email:{canon}", 5, 3600, "验证码请求过于频繁，请 1 小时后再试。")
    enforce_rate(f"signup-otp:ip:{ip_hash}", 10, 3600, "验证码请求过于频繁，请稍后再试。")
    count, retry = get_rate_count(f"signup-cooldown:{canon}", OTP_RESEND_COOLDOWN_S)
    if count > 0:
        raise ApiError(f"验证码发送太频繁，请 {retry} 秒后再试。", 429, "RATE_LIMITED", retry_after=retry)

    code = issue_otp(canon, "signup")
    mailer.send_verification_code(clean_email, code, "signup")
    bump_rate(f"signup-cooldown:{canon}", OTP_RESEND_COOLDOWN_S)
    out: dict[str, Any] = {"ok": True, "resend_after_s": OTP_RESEND_COOLDOWN_S}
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
    """Atomically verify OTP, claim a seat, create the account & store the gesture."""
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.redeem_signup(email, invite_code, code, gesture, ip_hash, device_hash, ua_hash)
    clean_email, canon = canonicalize_email(email)
    gesture_hash, gesture_salt = make_gesture_credentials(gesture)
    now = utc_now()
    now_s = iso(now)
    account_id = uuid.uuid4().hex
    review_shared_ip = _truthy("ITALK_REVIEW_ON_SHARED_IP", "1")
    enforce_rate(f"signup-verify:ip:{ip_hash}", 20, 600, "注册验证提交过于频繁，请稍后再试。")
    db.init_db()

    with db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _validate_invite_conn(conn, invite_code)
            ok, err = _verify_otp_in_conn(conn, canon, "signup", code)
            if not ok:
                conn.commit()  # keep the failed-attempt counter
                raise _otp_error(err)
            if _fetch_account(conn, "a.email_canonical = ?", (canon,)):
                conn.rollback()
                raise ApiError("该邮箱已注册，请直接登录。", 409, "EMAIL_TAKEN")
            if device_hash and _fetch_account(
                conn, "a.signup_device_hash = ? AND a.status != 'disabled'", (device_hash,)
            ):
                conn.rollback()
                raise ApiError("这台设备已领取过试用名额，请直接登录。", 409, "DEVICE_USED")
            seat = conn.execute(
                "SELECT seat_no FROM trial_seats WHERE account_id IS NULL ORDER BY seat_no LIMIT 1"
            ).fetchone()
            if seat is None:
                conn.rollback()
                raise ApiError("本轮 20 个试用名额已满，感谢关注！", 409, "SEAT_FULL")

            flags: dict[str, Any] = {}
            status = "active"
            cutoff = iso(now - timedelta(hours=24))
            shared = conn.execute(
                "SELECT 1 FROM accounts WHERE signup_ip_hash = ? AND created_at >= ? AND status != 'disabled' LIMIT 1",
                (ip_hash, cutoff),
            ).fetchone()
            if shared:
                flags["shared_ip"] = True
                if review_shared_ip:
                    status = "pending_review"
            if device_hash and conn.execute(
                "SELECT 1 FROM accounts WHERE signup_device_hash = ? LIMIT 1", (device_hash,)
            ).fetchone():
                flags["device_reused_history"] = True

            conn.execute(
                """
                INSERT INTO accounts(
                    id, role, username, email, email_canonical, status,
                    gesture_hash, gesture_salt, gesture_updated_at,
                    signup_device_hash, signup_ip_hash, signup_ua_hash,
                    flags, created_at, last_login_at
                ) VALUES(?, 'user', NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    clean_email,
                    canon,
                    status,
                    gesture_hash,
                    gesture_salt,
                    now_s,
                    device_hash,
                    ip_hash,
                    ua_hash,
                    json.dumps(flags, ensure_ascii=False),
                    now_s,
                    now_s,
                ),
            )
            conn.execute(
                "UPDATE trial_seats SET account_id = ?, assigned_at = ? WHERE seat_no = ?",
                (account_id, now_s, seat["seat_no"]),
            )
            db._ensure_profile(conn, account_id)
            _audit(conn, account_id, "signup", ip_hash, {"status": status, "seat_no": seat["seat_no"]})
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            msg = str(exc).lower()
            if "email_canonical" in msg:
                raise ApiError("该邮箱已注册，请直接登录。", 409, "EMAIL_TAKEN") from exc
            if "device" in msg:
                raise ApiError("这台设备已领取过试用名额，请直接登录。", 409, "DEVICE_USED") from exc
            raise

    account = get_account(account_id)
    assert account is not None
    return account


def _login_guard_key(account: dict[str, Any] | None, identifier: str) -> str:
    if account is not None:
        return f"acct:{account['id']}"
    return "ident:" + _hmac_hex("login-identifier", (identifier or "").strip().lower())


def _login_guard_status(guard_key: str) -> tuple[bool, int]:
    """Return ``(locked, retry_after_seconds)`` for a login guard key."""
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth._login_guard_status(guard_key)
    now = utc_now()
    now_s = iso(now)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT fail_count, locked_until FROM login_guards WHERE guard_key = ?",
            (guard_key,),
        ).fetchone()
        if row is None:
            return False, 0
        locked_until = row["locked_until"]
        if locked_until and str(locked_until) > now_s:
            try:
                retry = int(math.ceil((datetime.fromisoformat(str(locked_until)) - now).total_seconds()))
            except ValueError:
                retry = LOGIN_LOCK_SECONDS
            return True, max(1, retry)
        if not locked_until:
            return False, 0
        # Expired lock: remove so the next failure starts a fresh two-attempt window.
        conn.execute("DELETE FROM login_guards WHERE guard_key = ?", (guard_key,))
        conn.commit()
    return False, 0


def _record_login_failure(guard_key: str) -> tuple[bool, int]:
    """Record one failed login try. Returns ``(locked, retry_after_seconds)``."""
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth._record_login_failure(guard_key)
    now = utc_now()
    now_s = iso(now)
    with db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT fail_count, locked_until FROM login_guards WHERE guard_key = ?",
            (guard_key,),
        ).fetchone()
        if row is not None and row["locked_until"] and str(row["locked_until"]) > now_s:
            try:
                retry = int(math.ceil((datetime.fromisoformat(str(row["locked_until"])) - now).total_seconds()))
            except ValueError:
                retry = LOGIN_LOCK_SECONDS
            conn.rollback()
            return True, max(1, retry)
        failures = 0
        if row is not None and not row["locked_until"]:
            failures = int(row["fail_count"] or 0)
        failures += 1
        if failures >= LOGIN_MAX_FAILURES:
            locked_until = iso(now + timedelta(seconds=LOGIN_LOCK_SECONDS))
            conn.execute(
                "INSERT INTO login_guards(guard_key, fail_count, locked_until) VALUES(?,?,?) "
                "ON CONFLICT(guard_key) DO UPDATE SET fail_count = excluded.fail_count, locked_until = excluded.locked_until",
                (guard_key, failures, locked_until),
            )
            conn.commit()
            return True, LOGIN_LOCK_SECONDS
        conn.execute(
            "INSERT INTO login_guards(guard_key, fail_count, locked_until) VALUES(?,?,NULL) "
            "ON CONFLICT(guard_key) DO UPDATE SET fail_count = excluded.fail_count, locked_until = NULL",
            (guard_key, failures),
        )
        conn.commit()
        return False, 0


def _clear_login_guard(guard_key: str) -> None:
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth._clear_login_guard(guard_key)
        return
    with db.get_conn() as conn:
        conn.execute("DELETE FROM login_guards WHERE guard_key = ?", (guard_key,))
        conn.commit()


def _login_locked_error(retry_after: int) -> ApiError:
    return ApiError(
        f"已输错 {LOGIN_MAX_FAILURES} 次，请 {max(1, int(retry_after))} 秒后再试。",
        429,
        "LOGIN_LOCKED",
        retry_after=max(1, int(retry_after)),
    )


def _admin_token_value() -> str:
    return (os.getenv("ADMIN_TOKEN") or os.getenv("ITALK_ADMIN_TOKEN") or "").strip()


def _make_admin_challenge(account_id: str) -> str:
    exp = int(time.time()) + ADMIN_CHALLENGE_TTL_SECONDS
    nonce = secrets.token_urlsafe(9)
    raw = f"{account_id}|{exp}|{nonce}"
    sig = hmac.new(_secret(), ("admin-challenge|" + raw).encode("utf-8"), hashlib.sha256).hexdigest()
    enc = base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{enc}.{sig}"


def _decode_admin_challenge(challenge: str) -> str | None:
    try:
        enc, sig = (challenge or "").strip().split(".", 1)
        padded = enc + "=" * (-len(enc) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        expected = hmac.new(
            _secret(), ("admin-challenge|" + raw).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        account_id, exp_s, _nonce = raw.split("|", 2)
        if int(exp_s) < int(time.time()):
            return None
        return account_id
    except Exception:
        return None


def login(identifier: str, gesture: Any, ip_hash: str) -> dict[str, Any]:
    """Verify email/username + gesture.

    Returns the account dict for a normal user.  For an admin account the
    gesture is only step 1: the result is ``{requires_admin_token: True,
    admin_challenge: ...}`` and the caller must call ``verify_admin_token``.
    Wrong attempts (gesture OR admin token) share one 2-try / 60s guard.
    """
    ensure_admin_jz_once()
    account = find_account(identifier)
    guard_key = _login_guard_key(account, identifier)
    locked, retry = _login_guard_status(guard_key)
    if locked:
        raise _login_locked_error(retry)

    if account is None:
        # Burn an IP bucket so guessing accounts is rate-limited too.
        bump_rate(f"login-ip:{ip_hash}", 900)
        locked, retry = _record_login_failure(guard_key)
        if locked:
            raise _login_locked_error(retry)
        raise ApiError("账号或手势不正确。", 401, "LOGIN_FAILED")

    if account["status"] == "disabled":
        raise ApiError("该账号已停用，请联系管理员。", 403, "ACCOUNT_DISABLED")

    enforce_rate(f"login-ip:{ip_hash}", 30, 900, "登录尝试过于频繁，请稍后再试。")

    if not verify_gesture_credentials(gesture, account.get("gesture_salt"), account.get("gesture_hash")):
        locked, retry = _record_login_failure(guard_key)
        if locked:
            raise _login_locked_error(retry)
        raise ApiError("账号或手势不正确。", 401, "LOGIN_FAILED")

    if account.get("role") == "admin":
        if not _admin_token_value():
            raise ApiError("管理员二步验证尚未配置。", 503, "ADMIN_TOKEN_UNCONFIGURED")
        challenge = _make_admin_challenge(account["id"])
        if db.is_pg_backend():
            from . import pg_auth

            pg_auth._audit(account["id"], "admin_2fa_challenge", ip_hash, {})
        else:
            with db.get_conn() as conn:
                _audit(conn, account["id"], "admin_2fa_challenge", ip_hash, {})
                conn.commit()
        return {
            "requires_admin_token": True,
            "admin_challenge": challenge,
            "identifier": ADMIN_USERNAME,
        }

    _clear_login_guard(guard_key)
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.mark_last_login(account["id"])
    else:
        with db.get_conn() as conn:
            conn.execute("UPDATE accounts SET last_login_at = ? WHERE id = ?", (iso(), account["id"]))
            conn.commit()
    refreshed = get_account(account["id"])
    return refreshed or account


def verify_admin_token(challenge: str, token: str, ip_hash: str) -> dict[str, Any]:
    """Second step for admin login: verify ADMIN_TOKEN against the challenge."""
    account_id = _decode_admin_challenge(challenge)
    if account_id is None:
        raise ApiError("管理员验证已过期，请重新登录。", 400, "ADMIN_CHALLENGE_INVALID")
    account = get_account(account_id)
    if account is None or account.get("role") != "admin" or account.get("status") != "active":
        raise ApiError("管理员账号不可用。", 403, "ACCOUNT_DISABLED")

    guard_key = _login_guard_key(account, "")
    locked, retry = _login_guard_status(guard_key)
    if locked:
        raise _login_locked_error(retry)

    expected = _admin_token_value()
    if not expected:
        raise ApiError("管理员二步验证尚未配置。", 503, "ADMIN_TOKEN_UNCONFIGURED")

    supplied = (token or "").strip()
    if not hmac.compare_digest(expected, supplied):
        if db.is_pg_backend():
            from . import pg_auth

            pg_auth._audit(account["id"], "admin_token_fail", ip_hash, {})
        else:
            with db.get_conn() as conn:
                _audit(conn, account["id"], "admin_token_fail", ip_hash, {})
                conn.commit()
        locked, retry = _record_login_failure(guard_key)
        if locked:
            raise _login_locked_error(retry)
        raise ApiError("ADMIN_TOKEN 不正确。", 401, "ADMIN_TOKEN_INVALID")

    _clear_login_guard(guard_key)
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.mark_last_login(account["id"])
        pg_auth._audit(account["id"], "admin_2fa_success", ip_hash, {})
    else:
        with db.get_conn() as conn:
            conn.execute("UPDATE accounts SET last_login_at = ? WHERE id = ?", (iso(), account["id"]))
            _audit(conn, account["id"], "admin_2fa_success", ip_hash, {})
            conn.commit()
    refreshed = get_account(account["id"])
    assert refreshed is not None
    return refreshed


def request_login_code(email: str, ip_hash: str) -> dict[str, Any]:
    """Send a reset OTP for an existing account (generic response on unknown e-mail)."""
    clean_email, canon = canonicalize_email(email)
    enforce_rate(f"reset-otp:ip:{ip_hash}", 10, 3600, "请求过于频繁，请稍后再试。")
    enforce_rate(f"reset-otp:email:{canon}", 5, 3600, "请求过于频繁，请稍后再试。")
    count, retry = get_rate_count(f"reset-cooldown:{canon}", OTP_RESEND_COOLDOWN_S)
    if count > 0:
        raise ApiError(f"验证码发送太频繁，请 {retry} 秒后再试。", 429, "RATE_LIMITED", retry_after=retry)

    if db.is_pg_backend():
        from . import pg_auth

        account = pg_auth.find_account(canon)
    else:
        with db.get_conn() as conn:
            account = _fetch_account(conn, "a.email_canonical = ?", (canon,))
    out: dict[str, Any] = {"ok": True, "resend_after_s": OTP_RESEND_COOLDOWN_S}
    if account is not None and account["status"] != "disabled" and account.get("role") != "admin":
        code = issue_otp(canon, "reset")
        mailer.send_verification_code(clean_email, code, "reset")
        bump_rate(f"reset-cooldown:{canon}", OTP_RESEND_COOLDOWN_S)
        if mailer.dev_echo_enabled():
            out["dev_code"] = code
    return out


def reset_gesture_via_code(email: str, code: str, gesture: Any, ip_hash: str) -> dict[str, Any]:
    """Verify reset OTP → set a new gesture → revoke old sessions → return account."""
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.reset_gesture_via_code(email, code, gesture, ip_hash)
    _, canon = canonicalize_email(email)
    gesture_hash, gesture_salt = make_gesture_credentials(gesture)
    enforce_rate(f"reset-verify:ip:{ip_hash}", 15, 600, "验证码校验过于频繁，请稍后再试。")
    now_s = iso()

    with db.get_conn() as conn:
        account = _fetch_account(conn, "a.email_canonical = ?", (canon,))
        if account is None or account["status"] == "disabled" or account.get("role") == "admin":
            # Still consume an attempt to avoid easy enumeration / brute force.
            # Admin accounts use a fixed Z gesture and may not reset it via OTP.
            conn.execute("BEGIN IMMEDIATE")
            ok, _err = _verify_otp_in_conn(conn, canon, "reset", code)
            conn.commit()
            raise ApiError("邮箱或验证码不正确，请重新获取验证码。", 400, "OTP_INVALID")

        conn.execute("BEGIN IMMEDIATE")
        ok, err = _verify_otp_in_conn(conn, canon, "reset", code)
        if not ok:
            conn.commit()
            raise _otp_error(err)
        conn.execute(
            "UPDATE accounts SET gesture_hash = ?, gesture_salt = ?, gesture_updated_at = ? WHERE id = ?",
            (gesture_hash, gesture_salt, now_s, account["id"]),
        )
        conn.execute(
            "UPDATE auth_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
            (now_s, account["id"]),
        )
        _audit(conn, account["id"], "gesture_reset", ip_hash, {})
        conn.commit()

    # A successful e-mail-verified reset also lifts any login lockout.
    _clear_login_guard(f"acct:{account['id']}")
    clear_rate(f"gesture-fail:{account['id']}")
    refreshed = get_account(account["id"])
    assert refreshed is not None
    return refreshed


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def create_session(account_id: str, ip_hash: str = "") -> tuple[str, str]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.create_session(account_id, ip_hash)
    token = secrets.token_urlsafe(32)
    now = utc_now()
    ttl_days = max(1, _env_int("ITALK_SESSION_TTL_DAYS", 30))
    expires = iso(now + timedelta(days=ttl_days))
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO auth_sessions(token_hash, account_id, created_at, expires_at, last_seen_at, ip_hash) "
            "VALUES(?,?,?,?,?,?)",
            (hash_session_token(token), account_id, iso(now), expires, iso(now), ip_hash),
        )
        conn.commit()
    return token, expires


def get_session_account(token: str | None) -> dict[str, Any] | None:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.get_session_account(token)
    if not token:
        return None
    now_s = iso()
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT a.*, t.seat_no AS seat_no
            FROM auth_sessions s
            JOIN accounts a ON a.id = s.account_id
            LEFT JOIN trial_seats t ON t.account_id = a.id
            WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ?
              AND a.status != 'disabled'
            LIMIT 1
            """,
            (hash_session_token(token), now_s),
        ).fetchone()
        return dict(row) if row else None


def touch_session(token: str | None) -> None:
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.touch_session(token)
        return
    if not token:
        return
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE auth_sessions SET last_seen_at = ? WHERE token_hash = ?",
            (iso(), hash_session_token(token)),
        )
        conn.commit()


def revoke_session(token: str | None) -> None:
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.revoke_session(token)
        return
    if not token:
        return
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (iso(), hash_session_token(token)),
        )
        conn.commit()


def revoke_all_sessions(account_id: str) -> None:
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.revoke_all_sessions(account_id)
        return
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE auth_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
            (iso(), account_id),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Guest trial (once per device, no account, zero LLM)
# ---------------------------------------------------------------------------


def guest_status(device_hash: str | None) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.guest_status(device_hash)
    with db.get_conn() as conn:
        available = _guest_available(conn, device_hash)
    return {"available": available, "trial": get_trial_status(device_hash)}


def start_guest(device_hash: str, ip_hash: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.start_guest(device_hash, ip_hash)
    if not device_hash:
        raise ApiError("缺少设备标识，请刷新页面后重试。", 400, "DEVICE_MISSING")
    max_per_ip = max(1, _env_int("ITALK_GUEST_MAX_PER_IP_DAY", 5))
    count, retry = bump_rate(f"guest-ip:{ip_hash}", 86400)
    if count > max_per_ip:
        raise ApiError("今日游客试玩次数已达上限，请领取试用名额后继续。", 429, "RATE_LIMITED", retry_after=retry)

    now_s = iso()
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT 1 FROM guest_trials WHERE device_hash = ? LIMIT 1", (device_hash,)
        ).fetchone()
        if existing:
            raise ApiError(
                "本次游客试玩已使用过了，请领取试用名额继续练习。", 409, "GUEST_USED"
            )
        try:
            conn.execute(
                "INSERT INTO guest_trials(device_hash, ip_hash, created_at) VALUES(?,?,?)",
                (device_hash, ip_hash, now_s),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            raise ApiError("本次游客试玩已使用过了，请领取试用名额继续练习。", 409, "GUEST_USED") from exc
    return {"started": True, "guest_trial_id": device_hash[:16]}


def complete_guest(device_hash: str) -> None:
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.complete_guest(device_hash)
        return
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE guest_trials SET completed_at = ? WHERE device_hash = ? AND completed_at IS NULL",
            (iso(), device_hash),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# ADMIN account bootstrap + management
# ---------------------------------------------------------------------------


_admin_bootstrapped = False


def _is_strong_admin_token(token: str) -> bool:
    return bool(token) and len(token) >= 16 and not token.lower().startswith("change-me")


def _local_admin_bootstrap_enabled() -> bool:
    is_prod = os.getenv("ITALK_ENV", "").strip().lower() == "production"
    if is_prod:
        return _truthy("ITALK_ADMIN_JZ_BOOTSTRAP") and _is_strong_admin_token(_admin_token_value())
    return _truthy("ITALK_LOCAL_ADMIN_BOOTSTRAP") or _truthy("ITALK_ADMIN_JZ_BOOTSTRAP")


def ensure_admin_jz_once() -> None:
    """Best-effort once-per-process bootstrap for serverless cold starts."""
    global _admin_bootstrapped
    if _admin_bootstrapped or not _local_admin_bootstrap_enabled():
        return
    try:
        ensure_local_admin()
        _admin_bootstrapped = True
    except Exception:
        # Leave flag false so the next request can retry if transient.
        pass


def ensure_local_admin() -> None:
    """Seed/migrate the ADMIN_JZ account with the fixed Z gesture.

    In production (``ITALK_ENV=production``), ``ITALK_LOCAL_ADMIN_BOOTSTRAP`` is
    ignored; opt-in requires ``ITALK_ADMIN_JZ_BOOTSTRAP=1`` plus a strong
    non-placeholder ``ADMIN_TOKEN`` (>=16 chars).
    """
    global _admin_bootstrapped
    if not _local_admin_bootstrap_enabled():
        return
    if db.is_pg_backend():
        from . import pg_auth

        pg_auth.ensure_admin_jz(
            is_production=(os.getenv("ITALK_ENV", "").strip().lower() == "production")
        )
        _admin_bootstrapped = True
        return
    db.init_db()
    z_hash, z_salt = make_gesture_credentials(ADMIN_Z_GESTURE)
    now_s = iso()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM accounts WHERE username = ? LIMIT 1", (ADMIN_USERNAME,)
        ).fetchone()
        was_legacy = False
        if row is None:
            row = conn.execute(
                "SELECT * FROM accounts WHERE username = 'ADMIN' AND role = 'admin' LIMIT 1"
            ).fetchone()
            was_legacy = row is not None
        if row is not None:
            account_id = row["id"]
            conn.execute(
                "UPDATE accounts SET username = ?, role = 'admin', status = 'active', "
                "gesture_hash = ?, gesture_salt = ?, gesture_updated_at = ? WHERE id = ?",
                (ADMIN_USERNAME, z_hash, z_salt, now_s, account_id),
            )
            _audit(
                conn,
                account_id,
                "local_admin_migrated" if was_legacy else "local_admin_gesture_refresh",
                None,
                {"username": ADMIN_USERNAME, "gesture": "fixed-z"},
            )
        else:
            account_id = uuid.uuid4().hex
            conn.execute(
                """
                INSERT INTO accounts(
                    id, role, username, email, email_canonical, status,
                    gesture_hash, gesture_salt, gesture_updated_at,
                    signup_device_hash, signup_ip_hash, signup_ua_hash,
                    flags, created_at
                ) VALUES(?, 'admin', ?, ?, ?, 'active', ?, ?, ?, NULL, NULL, NULL, ?, ?)
                """,
                (
                    account_id,
                    ADMIN_USERNAME,
                    ADMIN_EMAIL,
                    ADMIN_EMAIL,
                    z_hash,
                    z_salt,
                    now_s,
                    json.dumps({"local_admin": True}),
                    now_s,
                ),
            )
            db._ensure_profile(conn, account_id)
            _audit(conn, account_id, "local_admin_bootstrap", None, {"username": ADMIN_USERNAME})
        conn.commit()


def admin_setup_available() -> bool:
    """Retired: ADMIN_JZ has a fixed Z gesture; there is no first-time setup flow."""
    return False


def set_admin_first_gesture(gesture: Any, ip_hash: str) -> dict[str, Any]:
    """Retired first-setup endpoint helper (kept so callers get a clear 410)."""
    raise ApiError(
        "管理员手势已固定为 Z 字形，不再支持首次设置。",
        410,
        "ADMIN_SETUP_REMOVED",
    )


def admin_overview() -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_overview()
    expire_stale_pending()
    with db.get_conn() as conn:
        cfg = _trial_config_row(conn)
        rows = conn.execute(
            """
            SELECT a.id, a.email, a.username, a.role, a.status, a.flags,
                   a.created_at, a.last_login_at, t.seat_no AS seat_no
            FROM accounts a
            LEFT JOIN trial_seats t ON t.account_id = a.id
            ORDER BY (a.role = 'admin') ASC, a.created_at ASC
            """
        ).fetchall()
        accounts = []
        for r in rows:
            item = dict(r)
            try:
                item["flags"] = json.loads(item.get("flags") or "{}")
            except (TypeError, json.JSONDecodeError):
                item["flags"] = {}
            item.pop("gesture_hash", None)
            accounts.append(item)
        seats = []
        for row in conn.execute(
            """
            SELECT s.seat_no, s.account_id, s.assigned_at, a.email, a.status, a.role
            FROM trial_seats s LEFT JOIN accounts a ON a.id = s.account_id
            ORDER BY s.seat_no
            """
        ).fetchall():
            seats.append(dict(row))
    trial = get_trial_status()
    from . import ai_clients

    return {
        "trial": trial,
        "asr": ai_clients.get_asr_switch_status(),
        "accounts": accounts,
        "seats": seats,
        "pending_count": sum(1 for a in accounts if a.get("status") == "pending_review"),
        "usage_today": _usage_today(),
        "invite_expires_at": cfg.get("invite_expires_at"),
    }


def _today_shanghai() -> str:
    return (utc_now() + timedelta(hours=8)).date().isoformat()


def _usage_today() -> dict[str, Any]:
    day = _today_shanghai()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM llm_usage_daily WHERE day = ?", (day,)).fetchone()
    if not row:
        return {
            "day": day, "analyses_started": 0, "analyses_completed": 0,
            "model_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
        }
    d = dict(row)
    d["day"] = str(d.get("day"))
    return d


def admin_rotate_invite(expires_in_days: int | None = None) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_rotate_invite(expires_in_days)
    code = generate_invite_code()
    now = utc_now()
    expires_at = iso(now + timedelta(days=int(expires_in_days))) if expires_in_days else None
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE trial_config SET invite_code_hash = ?, invite_expires_at = ?, signup_open = 1, updated_at = ? WHERE id = 1",
            (hash_invite(code), expires_at, iso(now)),
        )
        _audit(conn, None, "invite_rotate", None, {"expires_at": expires_at})
        conn.commit()
    return {"ok": True, "invite_code": code, "expires_at": expires_at, "trial": get_trial_status()}


def admin_update_settings(
    signup_open: bool | None = None,
    invite_expires_in_days: int | None = None,
    asr_engine: str | None = None,
) -> dict[str, Any]:
    from . import ai_clients

    norm_asr: str | None = None
    if asr_engine is not None:
        norm_asr = str(asr_engine).strip().lower()
        if norm_asr not in ("omni", "stepfun"):
            raise ApiError("不支持的 ASR 引擎选项（仅支持 omni / stepfun）。", 400, "INVALID_ASR_ENGINE")
        if norm_asr == "stepfun" and not ai_clients.ms.asr.api_key:
            raise ApiError(
                "未检测到 ASR_API_KEY，请先在服务端环境变量配置 StepFun API Key 并重新部署。",
                400,
                "ASR_KEY_MISSING",
            )
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_update_settings(signup_open, invite_expires_in_days, norm_asr)
    with db.get_conn() as conn:
        cfg = _trial_config_row(conn)
        updates: list[str] = []
        params: list[Any] = []
        if signup_open is not None:
            updates.append("signup_open = ?")
            params.append(1 if signup_open else 0)
        if invite_expires_in_days is not None:
            days = int(invite_expires_in_days)
            expires = iso(utc_now() + timedelta(days=days)) if days > 0 else None
            updates.append("invite_expires_at = ?")
            params.append(expires)
        if norm_asr is not None:
            updates.append("asr_engine = ?")
            params.append(norm_asr)
        if updates:
            updates.append("updated_at = ?")
            params.append(iso())
            conn.execute(f"UPDATE trial_config SET {', '.join(updates)} WHERE id = 1", (*params,))
            _audit(
                conn,
                None,
                "asr_engine_changed" if norm_asr is not None else "trial_settings",
                None,
                {
                    "signup_open": signup_open,
                    "invite_expires_in_days": invite_expires_in_days,
                    "asr_engine": norm_asr,
                },
            )
            conn.commit()
    if norm_asr is not None:
        db.invalidate_asr_engine_cache()
    return {
        "ok": True,
        "trial": get_trial_status(),
        "asr": ai_clients.get_asr_switch_status(),
    }


def _release_seat(conn: sqlite3.Connection, account_id: str) -> None:
    conn.execute(
        "UPDATE trial_seats SET account_id = NULL, assigned_at = NULL WHERE account_id = ?",
        (account_id,),
    )


def admin_approve_account(account_id: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_approve_account(account_id)
    with db.get_conn() as conn:
        row = _fetch_account(conn, "a.id = ?", (account_id,))
        if row is None:
            raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
        if row["status"] != "pending_review":
            raise ApiError("该账号不在待审核状态。", 400, "NOT_PENDING")
        conn.execute("UPDATE accounts SET status = 'active' WHERE id = ?", (account_id,))
        _audit(conn, account_id, "admin_approve", None, {})
        conn.commit()
    return {"ok": True, "account": public_account(get_account(account_id) or row), "trial": get_trial_status()}


def admin_reject_account(account_id: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_reject_account(account_id)
    with db.get_conn() as conn:
        row = _fetch_account(conn, "a.id = ?", (account_id,))
        if row is None:
            raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
        if row["status"] != "pending_review":
            raise ApiError("该账号不在待审核状态。", 400, "NOT_PENDING")
        conn.execute("UPDATE accounts SET status = 'disabled' WHERE id = ?", (account_id,))
        _release_seat(conn, account_id)
        conn.execute(
            "UPDATE auth_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
            (iso(), account_id),
        )
        _audit(conn, account_id, "admin_reject", None, {})
        conn.commit()
    return {"ok": True, "account": public_account(get_account(account_id) or row), "trial": get_trial_status()}


def admin_disable_account(account_id: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_disable_account(account_id)
    with db.get_conn() as conn:
        row = _fetch_account(conn, "a.id = ?", (account_id,))
        if row is None:
            raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
        if row["role"] == "admin":
            raise ApiError("不能停用管理员账号。", 400, "CANNOT_DISABLE_ADMIN")
        if row["status"] != "disabled":
            conn.execute("UPDATE accounts SET status = 'disabled' WHERE id = ?", (account_id,))
            _release_seat(conn, account_id)
            conn.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
                (iso(), account_id),
            )
            _audit(conn, account_id, "admin_disable", None, {})
            conn.commit()
    return {"ok": True, "account": public_account(get_account(account_id) or row), "trial": get_trial_status()}


def admin_enable_account(account_id: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_enable_account(account_id)
    with db.get_conn() as conn:
        row = _fetch_account(conn, "a.id = ?", (account_id,))
        if row is None:
            raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
        if row["role"] == "admin":
            return {"ok": True, "account": public_account(row), "trial": get_trial_status()}
        if row["status"] == "disabled":
            if row.get("seat_no") is None:
                seat = conn.execute(
                    "SELECT seat_no FROM trial_seats WHERE account_id IS NULL ORDER BY seat_no LIMIT 1"
                ).fetchone()
                if seat is None:
                    raise ApiError("当前没有空余席位，无法启用该账号。", 409, "SEAT_FULL")
                conn.execute(
                    "UPDATE trial_seats SET account_id = ?, assigned_at = ? WHERE seat_no = ?",
                    (account_id, iso(), seat["seat_no"]),
                )
            conn.execute(
                "UPDATE accounts SET status = 'active', signup_device_hash = NULL WHERE id = ?",
                (account_id,),
            )
            _audit(conn, account_id, "admin_enable", None, {})
            conn.commit()
    return {"ok": True, "account": public_account(get_account(account_id) or row), "trial": get_trial_status()}


def admin_revoke_sessions(account_id: str) -> dict[str, Any]:
    if db.is_pg_backend():
        from . import pg_auth

        return pg_auth.admin_revoke_sessions(account_id)
    with db.get_conn() as conn:
        if _fetch_account(conn, "a.id = ?", (account_id,)) is None:
            raise ApiError("账号不存在。", 404, "ACCOUNT_NOT_FOUND")
    revoke_all_sessions(account_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Device / UA / IP context helpers used by main.py
# ---------------------------------------------------------------------------


def device_context(request) -> tuple[str, str, bool]:
    """Return ``(device_token, device_hash, is_new_token)`` from the incoming request."""
    token = request.cookies.get(DEVICE_COOKIE)
    if token:
        return token, hash_device(token), False
    token = new_device_token()
    return token, hash_device(token), True


def set_device_cookie(response, token: str) -> None:
    response.set_cookie(
        key=DEVICE_COOKIE,
        value=token,
        max_age=DEVICE_COOKIE_MAX_AGE,
        httponly=True,
        secure=cookie_secure(),
        samesite="lax",
        path="/",
    )


def set_session_cookie(response, token: str, max_age: int) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=cookie_secure(),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response) -> None:
    response.delete_cookie(key=SESSION_COOKIE, path="/")


def session_max_age() -> int:
    return max(1, _env_int("ITALK_SESSION_TTL_DAYS", 30)) * 24 * 3600
