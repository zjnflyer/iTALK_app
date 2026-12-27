"""Shared test helpers for the user-system / guard tests and legacy E2E tests.

Only test-only state is touched here: the production code under ``app/`` is
never modified.  Helpers either use public app functions or insert rows through
the same SQLite connection the app uses.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app import auth, db, evaluator

# Non-weak gestures used across tests (4–9 distinct dots, not in WEAK_GESTURES).
GESTURE_A = [1, 5, 9, 6, 3]
GESTURE_B = [2, 4, 6, 8, 9]
GESTURE_C = [3, 7, 2, 9, 4]
WEAK_GESTURE = [1, 2, 3, 4]

QA_INVITE = "ITALK-QA-INVITE"
ADMIN_ACCOUNT_ID = "qa-admin"
ADMIN_EMAIL = "qa-admin@test.local"
DEFAULT_TEST_EMAIL = "local-mvp-user@test.local"

# Local admin bootstrap (ADMIN_JZ) + its fixed Z gesture and 2-step token.
# ADMIN_TEST_TOKEN must match BASE_TEST_ENV["ADMIN_TOKEN"] in conftest.py.
ADMIN_USERNAME = "ADMIN_JZ"
ADMIN_Z_GESTURE = [1, 2, 3, 5, 7, 8, 9]
ADMIN_TEST_TOKEN = "qa-admin-token"


# ---------------------------------------------------------------------------
# Accounts / sessions (cookie login for TestClient)
# ---------------------------------------------------------------------------


def ensure_account(
    account_id: str = db.DEFAULT_USER_ID,
    *,
    email: str | None = None,
    role: str = "user",
    status: str = "active",
    gesture: list[int] | None = None,
    seat_no: int | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    """Idempotently create an account row (+ profile) for cookie-based tests."""
    clean_email = email or f"{account_id}@test.local"
    _, canonical = auth.canonicalize_email(clean_email)
    gesture_hash = gesture_salt = None
    if gesture is not None:
        gesture_hash, gesture_salt = auth.make_gesture_credentials(gesture)
    now = auth.iso()
    db.init_db()
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO accounts(
                    id, role, username, email, email_canonical, status,
                    gesture_hash, gesture_salt, gesture_updated_at,
                    flags, created_at, last_login_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)
                """,
                (
                    account_id,
                    role,
                    username,
                    clean_email,
                    canonical,
                    status,
                    gesture_hash,
                    gesture_salt,
                    now if gesture_hash else None,
                    now,
                    now,
                ),
            )
        else:
            sets = ["role = ?", "status = ?"]
            params: list[Any] = [role, status]
            if gesture is not None:
                sets += ["gesture_hash = ?", "gesture_salt = ?", "gesture_updated_at = ?"]
                params += [gesture_hash, gesture_salt, now]
            conn.execute(
                f"UPDATE accounts SET {', '.join(sets)} WHERE id = ?", (*params, account_id)
            )
        if seat_no is not None:
            conn.execute(
                "UPDATE trial_seats SET account_id = NULL, assigned_at = NULL WHERE account_id = ?",
                (account_id,),
            )
            conn.execute(
                "UPDATE trial_seats SET account_id = ?, assigned_at = ? WHERE seat_no = ?",
                (account_id, now, seat_no),
            )
        db._ensure_profile(conn, account_id)
        conn.commit()
    account = auth.get_account(account_id)
    assert account is not None
    return account


def login_cookie(client, account_id: str = db.DEFAULT_USER_ID, **account_kwargs) -> str:
    """Create a real auth_sessions row and attach its cookie to ``client``."""
    ensure_account(account_id, **account_kwargs)
    token, _expires = auth.create_session(account_id)
    # httpx sends an empty-domain cookie to TestClient's ``testserver`` host.
    client.cookies.set(auth.SESSION_COOKIE, token)
    return token


def login_admin(client, account_id: str = ADMIN_ACCOUNT_ID, **account_kwargs) -> str:
    """Attach an admin session to ``client`` without touching trial seats."""
    kwargs = {"email": ADMIN_EMAIL, "role": "admin"}
    kwargs.update(account_kwargs)
    return login_cookie(client, account_id, **kwargs)


def admin_step1(
    client,
    *,
    identifier: str = ADMIN_USERNAME,
    gesture: list[int] = ADMIN_Z_GESTURE,
    ip: str = "10.99.0.1",
):
    """HTTP login step 1 for the local ADMIN_JZ (fixed Z gesture)."""
    return client.post(
        "/api/auth/login",
        json={"identifier": identifier, "gesture": gesture},
        headers={"EO-Connecting-IP": ip},
    )


def admin_step2(
    client,
    challenge: str,
    *,
    token: str = ADMIN_TEST_TOKEN,
    ip: str = "10.99.0.1",
):
    """HTTP login step 2 for the local ADMIN_JZ (ADMIN_TOKEN challenge)."""
    return client.post(
        "/api/auth/admin/verify-token",
        json={"challenge": challenge, "token": token},
        headers={"EO-Connecting-IP": ip},
    )


def login_admin_jz(client, *, ip: str = "10.99.0.1") -> str:
    """Complete the full 2-step ADMIN_JZ HTTP login; returns the admin account id."""
    step1 = admin_step1(client, ip=ip)
    assert step1.status_code == 200, step1.text
    step2 = admin_step2(client, step1.json()["admin_challenge"], ip=ip)
    assert step2.status_code == 200, step2.text
    return step2.json()["account"]["id"]


def set_device(client, device_token: str) -> None:
    """Simulate another browser/device for guest/trial/device-reuse checks."""
    client.cookies.set(auth.DEVICE_COOKIE, device_token)


def open_signup(invite_code: str = QA_INVITE) -> str:
    """Open signup with a known invite code (equivalent to ADMIN invite/rotate)."""
    db.init_db()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE trial_config SET signup_open = 1, invite_code_hash = ?, "
            "invite_expires_at = NULL, updated_at = ? WHERE id = 1",
            (auth.hash_invite(invite_code), auth.iso()),
        )
        conn.commit()
    return invite_code


def signup_via_api(
    client,
    email: str,
    invite_code: str = QA_INVITE,
    *,
    gesture: list[int] = GESTURE_A,
    ip: str = "10.0.0.10",
    device: str = "qa-device",
    request_only: bool = False,
):
    """Full request-code → dev_code → verify signup flow through the HTTP API."""
    set_device(client, device)
    headers = {"EO-Connecting-IP": ip}
    req = client.post(
        "/api/auth/signup/request-code",
        json={"email": email, "invite_code": invite_code},
        headers=headers,
    )
    if request_only:
        return req
    assert req.status_code == 200, req.text
    code = req.json()["dev_code"]
    return client.post(
        "/api/auth/signup/verify",
        json={"email": email, "invite_code": invite_code, "code": code, "gesture": gesture},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Fake analyzers (no real LLM, no real audio upload)
# ---------------------------------------------------------------------------


def patch_analyzers(monkeypatch, *, sleep_s: float = 0.0, calls: list | None = None) -> list:
    """Replace upload transcoding + evaluator calls with async stubs.

    Returns a list recording ``(kind, kwargs)`` for every stub invocation so
    tests can assert whether the guarded evaluator actually ran.
    """
    from app import main as app_main

    recorded = calls if calls is not None else []

    async def fake_save_upload_and_transcode(audio, tmp_dir):
        path = tmp_dir / "stub.wav"
        path.write_bytes(b"RIFF" + b"\x00" * 800)
        return path

    async def fake_warmup(**kwargs):
        recorded.append(("warmup", kwargs))
        if sleep_s:
            await asyncio.sleep(sleep_s)
        return {"passed": True, "stub": True, "kind": "warmup"}

    async def fake_practice(**kwargs):
        recorded.append(("practice", kwargs))
        if sleep_s:
            await asyncio.sleep(sleep_s)
        return {"stub": True, "kind": "practice", "session_id": "stub-session"}

    monkeypatch.setattr(app_main, "_save_upload_and_transcode", fake_save_upload_and_transcode)
    monkeypatch.setattr(app_main.evaluator, "evaluate_warmup", fake_warmup)
    monkeypatch.setattr(app_main.evaluator, "evaluate_practice", fake_practice)
    return recorded


def forbid_llm(monkeypatch, calls: list | None = None) -> list:
    """Make every LLM/evaluator entry point raise if anything invokes it."""
    from app import ai_clients

    recorded = calls if calls is not None else []

    async def forbidden(*args, **kwargs):
        recorded.append((args, kwargs))
        raise AssertionError("LLM path must not be reached in this test")

    monkeypatch.setattr(ai_clients, "transcribe_and_listen", forbidden)
    monkeypatch.setattr(ai_clients, "transcribe_wav_chunked_omni", forbidden)
    monkeypatch.setattr(ai_clients, "chat_text_json", forbidden)
    monkeypatch.setattr(evaluator, "evaluate_warmup", forbidden)
    monkeypatch.setattr(evaluator, "evaluate_practice", forbidden)
    return recorded


def _fake_audio() -> dict[str, tuple[str, bytes, str]]:
    return {"audio": ("probe.wav", b"RIFF" + b"\x00" * 1024, "audio/wav")}


def post_warmup_analyze(client, attempt_id: str | None = None, *, headers: dict | None = None):
    data = {"warmup_type": "M01", "payload_json": "{}", "events_json": "{}"}
    if attempt_id is not None:
        data["attempt_id"] = attempt_id
    return client.post(
        "/api/warmup/analyze",
        files=_fake_audio(),
        data=data,
        headers=headers or {},
    )


def post_practice_analyze(client, attempt_id: str | None = None, *, headers: dict | None = None):
    data = {"practice_type": "M07", "payload_json": "{}", "events_json": "{}"}
    if attempt_id is not None:
        data["attempt_id"] = attempt_id
    return client.post(
        "/api/practice/analyze",
        files=_fake_audio(),
        data=data,
        headers=headers or {},
    )
