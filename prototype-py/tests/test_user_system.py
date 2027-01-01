"""User-system / LLM-guard regression tests for iTALK.

All tests are hermetic: no real model API, SMTP, or external network is used.
The evaluator entry points are replaced by async stubs and uploads are short-
circuited so the whole file runs in seconds.

Coverage map (see task-3/task-5 / iTALK_User_System_Design.md):
A. Gesture signup/login (2 failures → 60s guard), ADMIN_JZ fixed-Z 2-step + ADMIN_TOKEN,
   OTP reset/lockout recovery, invite rotation
B. E-mail canonicalization / disposable domains / device binding
C. 20 trial seats: sequential exhaustion + concurrent claim invariants
D. Shared-IP pending review, approve/reject/timeout seat release
E. Guest trial: once per device, no LLM, no persistence, IP daily cap
F. Admin overview/permissions/invite invalidation/settings/disable-enable/revoke
G. Attempt one-time claims, expiry, active-attempt cap, LLM slot, budget, daily limit,
   analysis timeout, Test-Workbench bypass
H. Cross-account isolation (reflect/clips), legacy header ignored, test-mode gate
I. Session expiry / logout revocation
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth, db, llm_guard, main as app_main
from app.errors import ApiError
from app.main import app
from tests.qa_helpers import (
    ADMIN_TEST_TOKEN,
    ADMIN_USERNAME,
    ADMIN_Z_GESTURE,
    GESTURE_A,
    GESTURE_B,
    GESTURE_C,
    WEAK_GESTURE,
    admin_step1,
    admin_step2,
    ensure_account,
    forbid_llm,
    login_admin,
    login_admin_jz,
    login_cookie,
    open_signup,
    patch_analyzers,
    post_practice_analyze,
    post_warmup_analyze,
    set_device,
    signup_via_api,
)

# =========================================================================
# A. Authentication / gesture / admin bootstrap
# =========================================================================


def test_unauthenticated_bootstrap_requires_login_and_auth_session_is_public(isolated_db):
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap")
        assert boot.status_code == 401
        assert boot.json()["code"] == "AUTH_REQUIRED"

        # No implicit fallback to local-mvp-user for any business endpoint.
        assert client.get("/api/sessions").status_code == 401

        sess = client.get("/api/auth/session")
        assert sess.status_code == 200
        body = sess.json()
        assert body["authenticated"] is False
        assert body["admin_setup_available"] is False  # conftest disables bootstrap by default
        assert body["trial"]["seat_limit"] == 20
        assert body["trial"]["seats_taken"] == 0
        assert body["trial"]["guest_available"] is True


def test_admin_jz_bootstrap_two_step_login_signup_and_logout(isolated_db, monkeypatch):
    """ADMIN_JZ seed → fixed Z gesture → challenge → ADMIN_TOKEN → invite/signup/login."""
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TEST_TOKEN)
    with TestClient(app) as client:
        # 1. Lifespan seeds exactly one ADMIN_JZ (no legacy ADMIN, no trial seat).
        with db.get_conn() as conn:
            admins = [
                dict(r)
                for r in conn.execute(
                    "SELECT a.id, a.username, a.email, a.role, a.status, t.seat_no AS seat_no "
                    "FROM accounts a LEFT JOIN trial_seats t ON t.account_id = a.id "
                    "WHERE a.role = 'admin'"
                ).fetchall()
            ]
            legacy_admin = conn.execute(
                "SELECT 1 FROM accounts WHERE username = 'ADMIN'"
            ).fetchone()
        assert legacy_admin is None
        assert len(admins) == 1
        admin_row = admins[0]
        admin_id = admin_row["id"]
        assert ADMIN_USERNAME == "ADMIN_JZ"
        assert admin_row["username"] == ADMIN_USERNAME
        assert admin_row["email"] == "admin@italk.local"
        assert admin_row["role"] == "admin"
        assert admin_row["status"] == "active"
        assert admin_row["seat_no"] is None  # ADMIN_JZ never consumes a trial seat

        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess["admin_setup_available"] is False  # compatibility field, always false now
        assert sess["trial"]["seats_taken"] == 0

        # 2. The old first-gesture flow is retired: HTTP route gone, helper returns 410.
        first_gesture = client.post(
            "/api/auth/admin/first-gesture", json={"gesture": ADMIN_Z_GESTURE}
        )
        assert first_gesture.status_code in (404, 405)
        with pytest.raises(ApiError) as excinfo:
            auth.set_admin_first_gesture(ADMIN_Z_GESTURE, "")
        assert excinfo.value.status_code == 410
        assert excinfo.value.code == "ADMIN_SETUP_REMOVED"

        # Legacy username "ADMIN" no longer exists → 401 LOGIN_FAILED on first try.
        old_admin = admin_step1(client, identifier="ADMIN", ip="10.50.0.1")
        assert old_admin.status_code == 401
        assert old_admin.json()["code"] == "LOGIN_FAILED"

        # 3. Fixed Z gesture: step 1 → challenge only, no session/cookie.
        step1 = admin_step1(client, ip="10.50.0.2")
        assert step1.status_code == 200, step1.text
        s1 = step1.json()
        assert s1["ok"] is True
        assert s1["requires_admin_token"] is True
        assert s1["identifier"] == "ADMIN_JZ"
        assert s1["admin_challenge"]
        assert "authenticated" not in s1
        assert client.cookies.get(auth.SESSION_COOKIE) is None
        assert client.get("/api/bootstrap").status_code == 401
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM audit_events WHERE account_id = ? AND kind = 'admin_2fa_challenge'",
                (admin_id,),
            ).fetchone()["c"] >= 1

        # 4. Wrong token: 401 ADMIN_TOKEN_INVALID (first failure only). The same
        #    challenge is still usable for a retry with the right token.
        wrong_token = admin_step2(
            client,
            s1["admin_challenge"],
            token="definitely-not-the-admin-token",
            ip="10.50.0.2",
        )
        assert wrong_token.status_code == 401
        assert wrong_token.json()["code"] == "ADMIN_TOKEN_INVALID"
        assert client.cookies.get(auth.SESSION_COOKIE) is None
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM audit_events WHERE account_id = ? AND kind = 'admin_token_fail'",
                (admin_id,),
            ).fetchone()["c"] == 1

        step2 = admin_step2(client, s1["admin_challenge"], ip="10.50.0.2")
        assert step2.status_code == 200, step2.text
        s2 = step2.json()
        assert s2["ok"] is True
        assert s2["authenticated"] is True
        assert s2["is_admin"] is True
        assert s2["admin_setup_available"] is False
        assert s2["account"]["id"] == admin_id
        assert s2["account"]["username"] == ADMIN_USERNAME
        assert s2["account"]["role"] == "admin"
        assert s2["account"]["seat_no"] is None
        assert s2["trial"]["seats_taken"] == 0
        assert client.cookies.get(auth.SESSION_COOKIE) is not None
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM audit_events WHERE account_id = ? AND kind = 'admin_2fa_success'",
                (admin_id,),
            ).fetchone()["c"] == 1
            # The admin account's guard is cleared (the old "ADMIN" ident guard is separate).
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM login_guards WHERE guard_key = ?",
                (f"acct:{admin_id}",),
            ).fetchone()["c"] == 0

        boot = client.get("/api/bootstrap")
        assert boot.status_code == 200
        assert boot.json()["test_mode"]["active_user_id"] == admin_id
        overview = client.get("/api/admin/overview")
        assert overview.status_code == 200, overview.text
        overview_admins = [a for a in overview.json()["accounts"] if a["role"] == "admin"]
        assert len(overview_admins) == 1
        assert overview_admins[0]["username"] == ADMIN_USERNAME
        assert overview_admins[0]["seat_no"] is None

        # 5. Invite rotation works under the new admin session.
        rot = client.post("/api/admin/invite/rotate", json={"expires_in_days": 7})
        assert rot.status_code == 200, rot.text
        invite_code = rot.json()["invite_code"]
        assert invite_code.startswith("ITALK-")
        assert rot.json()["trial"]["signup_open"] is True
        assert rot.json()["trial"]["seats_taken"] == 0

        # 6. Logout invalidates the admin session; logging back in needs both steps.
        assert client.post("/api/auth/logout").json()["ok"] is True
        assert client.get("/api/bootstrap").status_code == 401
        assert login_admin_jz(client, ip="10.50.0.3") == admin_id
        assert client.get("/api/bootstrap").status_code == 200
        assert client.post("/api/auth/logout").json()["ok"] is True

        # 7. Full invite → OTP → gesture signup; admin did not occupy seat #1.
        email = "Alice@Example.com"
        headers = {"EO-Connecting-IP": "10.50.0.4"}
        req = client.post(
            "/api/auth/signup/request-code",
            json={"email": email, "invite_code": invite_code},
            headers=headers,
        )
        assert req.status_code == 200, req.text
        req_json = req.json()
        assert req_json["ok"] is True
        assert len(req_json["dev_code"]) == 6
        assert req_json["resend_after_s"] > 0

        ver = client.post(
            "/api/auth/signup/verify",
            json={
                "email": email,
                "invite_code": invite_code,
                "code": req_json["dev_code"],
                "gesture": GESTURE_B,
            },
            headers=headers,
        )
        assert ver.status_code == 200, ver.text
        vj = ver.json()
        assert vj["authenticated"] is True
        assert vj["is_admin"] is False
        assert vj["account"]["status"] == "active"
        assert vj["account"]["seat_no"] == 1  # admin did not occupy seat #1
        assert vj["trial"]["seats_taken"] == 1
        assert vj["trial"]["seats_remaining"] == 19
        assert client.get("/api/bootstrap").status_code == 200

        # 8. Normal user logout → wrong gesture 401 → correct gesture 200 (1-step, no 2FA).
        assert client.post("/api/auth/logout").json()["ok"] is True
        assert client.get("/api/bootstrap").status_code == 401
        wrong = client.post(
            "/api/auth/login", json={"identifier": "ALICE@example.com", "gesture": GESTURE_A}
        )
        assert wrong.status_code == 401
        assert wrong.json()["code"] == "LOGIN_FAILED"
        ok = client.post(
            "/api/auth/login", json={"identifier": "ALICE@example.com", "gesture": GESTURE_B}
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["authenticated"] is True
        assert ok.json()["is_admin"] is False
        assert "requires_admin_token" not in ok.json()
        assert ok.json()["account"]["seat_no"] == 1
        assert client.get("/api/bootstrap").status_code == 200


def test_admin_wrong_token_twice_locks_and_sql_expiry_unlocks(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    with TestClient(app) as client:
        step1 = admin_step1(client, ip="10.64.0.1")
        assert step1.status_code == 200, step1.text
        challenge = step1.json()["admin_challenge"]

        first = admin_step2(client, challenge, token="wrong-token", ip="10.64.0.1")
        assert first.status_code == 401
        assert first.json()["code"] == "ADMIN_TOKEN_INVALID"
        second = admin_step2(client, challenge, token="wrong-token", ip="10.64.0.1")
        assert second.status_code == 429
        assert second.json()["code"] == "LOGIN_LOCKED"
        assert second.headers["Retry-After"] == "60"
        assert client.cookies.get(auth.SESSION_COOKIE) is None

        # Lock blocks both steps, even with the correct secret.
        blocked_step1 = admin_step1(client, ip="10.64.0.1")
        assert blocked_step1.status_code == 429
        assert blocked_step1.json()["code"] == "LOGIN_LOCKED"
        assert int(blocked_step1.headers["Retry-After"]) > 0
        blocked_step2 = admin_step2(client, challenge, ip="10.64.0.1")
        assert blocked_step2.status_code == 429
        assert blocked_step2.json()["code"] == "LOGIN_LOCKED"
        assert client.get("/api/bootstrap").status_code == 401

        with db.get_conn() as conn:
            guard = dict(conn.execute("SELECT * FROM login_guards").fetchone())
            admin_id = conn.execute(
                "SELECT id FROM accounts WHERE username = ?", (ADMIN_USERNAME,)
            ).fetchone()["id"]
        assert guard["guard_key"] == f"acct:{admin_id}"
        assert guard["fail_count"] == 2
        assert guard["locked_until"]
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM audit_events WHERE account_id = ? AND kind = 'admin_token_fail'",
                (admin_id,),
            ).fetchone()["c"] == 2

        # Simulate the 60-second lock expiring (do not actually wait).
        past = (auth.utc_now() - timedelta(seconds=1)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE login_guards SET locked_until = ? WHERE guard_key = ?",
                (past, guard["guard_key"]),
            )
            conn.commit()

        retry_step1 = admin_step1(client, ip="10.64.0.1")
        assert retry_step1.status_code == 200, retry_step1.text
        retry_step2 = admin_step2(client, retry_step1.json()["admin_challenge"], ip="10.64.0.1")
        assert retry_step2.status_code == 200, retry_step2.text
        assert retry_step2.json()["is_admin"] is True
        assert client.get("/api/bootstrap").status_code == 200
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM login_guards").fetchone()["c"] == 0


def test_admin_gesture_and_token_failures_share_one_guard(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    with TestClient(app) as client:
        wrong_gesture = admin_step1(client, gesture=GESTURE_A, ip="10.65.0.1")
        assert wrong_gesture.status_code == 401
        assert wrong_gesture.json()["code"] == "LOGIN_FAILED"
        with db.get_conn() as conn:
            assert conn.execute("SELECT fail_count FROM login_guards").fetchone()["fail_count"] == 1

        # Correct gesture is accepted as step 1 (the guard is not cleared yet).
        step1 = admin_step1(client, ip="10.65.0.1")
        assert step1.status_code == 200, step1.text
        wrong_token = admin_step2(
            client, step1.json()["admin_challenge"], token="wrong-token", ip="10.65.0.1"
        )
        assert wrong_token.status_code == 429  # shared guard: 1 gesture + 1 token failure = 2
        assert wrong_token.json()["code"] == "LOGIN_LOCKED"
        assert wrong_token.headers["Retry-After"] == "60"
        assert client.cookies.get(auth.SESSION_COOKIE) is None

        past = (auth.utc_now() - timedelta(seconds=1)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute("UPDATE login_guards SET locked_until = ?", (past,))
            conn.commit()

        retry_step1 = admin_step1(client, ip="10.65.0.1")
        assert retry_step1.status_code == 200, retry_step1.text
        retry_step2 = admin_step2(client, retry_step1.json()["admin_challenge"], ip="10.65.0.1")
        assert retry_step2.status_code == 200, retry_step2.text
        assert client.get("/api/bootstrap").status_code == 200


def test_admin_challenge_tampered_or_expired_is_rejected(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    with TestClient(app) as client:
        step1 = admin_step1(client, ip="10.66.0.1")
        assert step1.status_code == 200, step1.text
        challenge = step1.json()["admin_challenge"]

        tampered = challenge[:-2] + ("aa" if not challenge.endswith("aa") else "bb")
        tampered_resp = admin_step2(client, tampered, ip="10.66.0.1")
        assert tampered_resp.status_code == 400
        assert tampered_resp.json()["code"] == "ADMIN_CHALLENGE_INVALID"
        assert client.cookies.get(auth.SESSION_COOKIE) is None

        # Sign a challenge with the clock 400s in the past → already expired.
        real_time = time.time
        with monkeypatch.context() as mp:
            mp.setattr(auth.time, "time", lambda: real_time() - 400)
            expired_step1 = admin_step1(client, ip="10.66.0.1")
        assert expired_step1.status_code == 200, expired_step1.text
        expired_resp = admin_step2(
            client, expired_step1.json()["admin_challenge"], ip="10.66.0.1"
        )
        assert expired_resp.status_code == 400
        assert expired_resp.json()["code"] == "ADMIN_CHALLENGE_INVALID"

        garbage_resp = admin_step2(client, "this-is-not-a-challenge", ip="10.66.0.1")
        assert garbage_resp.status_code == 400
        assert garbage_resp.json()["code"] == "ADMIN_CHALLENGE_INVALID"
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM login_guards").fetchone()["c"] == 0

        # Invalid challenges never count as failures; a real challenge still works.
        fresh_step1 = admin_step1(client, ip="10.66.0.1")
        assert fresh_step1.status_code == 200, fresh_step1.text
        fresh_step2 = admin_step2(
            client, fresh_step1.json()["admin_challenge"], ip="10.66.0.1"
        )
        assert fresh_step2.status_code == 200, fresh_step2.text
        assert client.get("/api/bootstrap").status_code == 200


def test_admin_token_missing_is_503_and_italk_fallback_works(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    with TestClient(app) as client:
        monkeypatch.setenv("ADMIN_TOKEN", "")
        monkeypatch.setenv("ITALK_ADMIN_TOKEN", "")
        missing = admin_step1(client, ip="10.67.0.1")
        assert missing.status_code == 503
        assert missing.json()["code"] == "ADMIN_TOKEN_UNCONFIGURED"
        assert client.cookies.get(auth.SESSION_COOKIE) is None
        assert client.get("/api/bootstrap").status_code == 401

        # ITALK_ADMIN_TOKEN is accepted as a fallback when ADMIN_TOKEN is unset.
        monkeypatch.setenv("ITALK_ADMIN_TOKEN", ADMIN_TEST_TOKEN)
        step1 = admin_step1(client, ip="10.67.0.1")
        assert step1.status_code == 200, step1.text
        challenge = step1.json()["admin_challenge"]

        # Token disappears between step 1 and step 2 → step 2 also returns 503.
        monkeypatch.setenv("ITALK_ADMIN_TOKEN", "")
        missing_step2 = admin_step2(client, challenge, ip="10.67.0.1")
        assert missing_step2.status_code == 503
        assert missing_step2.json()["code"] == "ADMIN_TOKEN_UNCONFIGURED"
        assert client.cookies.get(auth.SESSION_COOKIE) is None

        # Restoring the fallback lets the still-valid challenge complete.
        monkeypatch.setenv("ITALK_ADMIN_TOKEN", ADMIN_TEST_TOKEN)
        ok = admin_step2(client, challenge, ip="10.67.0.1")
        assert ok.status_code == 200, ok.text
        assert ok.json()["is_admin"] is True
        assert client.get("/api/bootstrap").status_code == 200


def test_legacy_admin_username_is_migrated_to_admin_jz(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    old_hash, old_salt = auth.make_gesture_credentials(GESTURE_A)
    now = auth.iso()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO accounts(id, role, username, email, email_canonical, status, "
            "gesture_hash, gesture_salt, gesture_updated_at, flags, created_at) "
            "VALUES(?, 'admin', 'ADMIN', 'admin@italk.local', 'admin@italk.local', 'active', ?, ?, ?, '{}', ?)",
            ("legacy-admin-id", old_hash, old_salt, now, now),
        )
        conn.commit()

    with TestClient(app) as client:
        with db.get_conn() as conn:
            row = dict(
                conn.execute(
                    "SELECT * FROM accounts WHERE id = ?", ("legacy-admin-id",)
                ).fetchone()
            )
            assert conn.execute("SELECT 1 FROM accounts WHERE username = 'ADMIN'").fetchone() is None
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM accounts WHERE role = 'admin'"
            ).fetchone()["c"] == 1
            assert conn.execute(
                "SELECT 1 FROM trial_seats WHERE account_id = ?", ("legacy-admin-id",)
            ).fetchone() is None
            audit_kinds = [
                r["kind"]
                for r in conn.execute(
                    "SELECT kind FROM audit_events WHERE account_id = ?", ("legacy-admin-id",)
                )
            ]
        assert row["username"] == ADMIN_USERNAME
        assert row["role"] == "admin"
        assert row["status"] == "active"
        assert row["email"] == "admin@italk.local"
        assert "local_admin_migrated" in audit_kinds
        assert auth.verify_gesture_credentials(ADMIN_Z_GESTURE, row["gesture_salt"], row["gesture_hash"]) is True
        assert auth.verify_gesture_credentials(GESTURE_A, row["gesture_salt"], row["gesture_hash"]) is False
        first_hash = row["gesture_hash"]

        # The retired username cannot log in.
        old_login = admin_step1(client, identifier="ADMIN", ip="10.68.0.1")
        assert old_login.status_code == 401
        assert old_login.json()["code"] == "LOGIN_FAILED"

        # Fixed Z + ADMIN_TOKEN works for the migrated account (same row id, no seat).
        step1 = admin_step1(client, ip="10.68.0.2")
        assert step1.status_code == 200, step1.text
        step2 = admin_step2(client, step1.json()["admin_challenge"], ip="10.68.0.2")
        assert step2.status_code == 200, step2.text
        assert step2.json()["account"]["id"] == "legacy-admin-id"
        assert step2.json()["account"]["username"] == ADMIN_USERNAME
        assert step2.json()["account"]["seat_no"] is None

    # Every startup rewrites the fixed-Z hash with a fresh salt (old hash must differ).
    with TestClient(app):
        with db.get_conn() as conn:
            refreshed = dict(
                conn.execute(
                    "SELECT * FROM accounts WHERE id = ?", ("legacy-admin-id",)
                ).fetchone()
            )
        assert refreshed["username"] == ADMIN_USERNAME
        assert refreshed["gesture_hash"] != first_hash
        assert auth.verify_gesture_credentials(ADMIN_Z_GESTURE, refreshed["gesture_salt"], refreshed["gesture_hash"]) is True

    # ...and the fixed Z gesture still logs in after the restart.
    with TestClient(app) as client:
        step1 = admin_step1(client, ip="10.68.0.3")
        assert step1.status_code == 200, step1.text
        step2 = admin_step2(client, step1.json()["admin_challenge"], ip="10.68.0.3")
        assert step2.status_code == 200, step2.text


def test_admin_email_otp_never_issues_or_resets_fixed_gesture(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    with TestClient(app) as client:
        with db.get_conn() as conn:
            admin_id = conn.execute(
                "SELECT id FROM accounts WHERE username = ?", (ADMIN_USERNAME,)
            ).fetchone()["id"]

        requested = client.post(
            "/api/auth/login/request-code",
            json={"email": "admin@italk.local"},
            headers={"EO-Connecting-IP": "10.69.0.1"},
        )
        assert requested.status_code == 200, requested.text
        body = requested.json()
        assert body["ok"] is True
        assert "dev_code" not in body
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM email_otps WHERE email_canonical = 'admin@italk.local' AND purpose = 'reset'"
            ).fetchone()["c"] == 0

        # Even a valid reset OTP inserted directly cannot reset the admin gesture.
        code = auth.issue_otp("admin@italk.local", "reset")
        reset = client.post(
            "/api/auth/login/verify-code",
            json={"email": "admin@italk.local", "code": code, "gesture": GESTURE_B},
            headers={"EO-Connecting-IP": "10.69.0.2"},
        )
        assert reset.status_code == 400
        assert reset.json()["code"] == "OTP_INVALID"
        assert client.cookies.get(auth.SESSION_COOKIE) is None

        with db.get_conn() as conn:
            row = dict(
                conn.execute("SELECT * FROM accounts WHERE id = ?", (admin_id,)).fetchone()
            )
        assert auth.verify_gesture_credentials(ADMIN_Z_GESTURE, row["gesture_salt"], row["gesture_hash"]) is True
        assert auth.verify_gesture_credentials(GESTURE_B, row["gesture_salt"], row["gesture_hash"]) is False

        # The fixed Z gesture + ADMIN_TOKEN still logs in.
        step1 = admin_step1(client, ip="10.69.0.3")
        assert step1.status_code == 200, step1.text
        step2 = admin_step2(client, step1.json()["admin_challenge"], ip="10.69.0.3")
        assert step2.status_code == 200, step2.text
        assert client.get("/api/bootstrap").status_code == 200


def test_successful_login_clears_failure_guard(isolated_db):
    ensure_account("clear-user", email="clear@example.com", gesture=GESTURE_A)
    with TestClient(app) as client:
        first_wrong = client.post(
            "/api/auth/login", json={"identifier": "clear@example.com", "gesture": GESTURE_B}
        )
        assert first_wrong.status_code == 401
        assert first_wrong.json()["code"] == "LOGIN_FAILED"
        with db.get_conn() as conn:
            guard = dict(
                conn.execute(
                    "SELECT * FROM login_guards WHERE guard_key = 'acct:clear-user'"
                ).fetchone()
            )
        assert guard["fail_count"] == 1
        assert guard["locked_until"] is None

        good = client.post(
            "/api/auth/login", json={"identifier": "clear@example.com", "gesture": GESTURE_A}
        )
        assert good.status_code == 200, good.text
        assert good.json()["authenticated"] is True
        assert good.json()["is_admin"] is False
        assert "requires_admin_token" not in good.json()  # normal users stay 1-step
        assert client.get("/api/bootstrap").status_code == 200
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM login_guards WHERE guard_key = 'acct:clear-user'"
            ).fetchone()["c"] == 0

        # Guard was cleared: the next single failure is 401 again, not 429.
        further_wrong = client.post(
            "/api/auth/login", json={"identifier": "clear@example.com", "gesture": GESTURE_B}
        )
        assert further_wrong.status_code == 401
        assert further_wrong.json()["code"] == "LOGIN_FAILED"
        with db.get_conn() as conn:
            guard = dict(
                conn.execute(
                    "SELECT * FROM login_guards WHERE guard_key = 'acct:clear-user'"
                ).fetchone()
            )
        assert guard["fail_count"] == 1
        assert guard["locked_until"] is None

        again = client.post(
            "/api/auth/login", json={"identifier": "clear@example.com", "gesture": GESTURE_A}
        )
        assert again.status_code == 200, again.text


def test_unknown_identifier_locks_after_two_failures(isolated_db):
    with TestClient(app) as client:
        headers = {"EO-Connecting-IP": "10.70.0.1"}
        first = client.post(
            "/api/auth/login",
            json={"identifier": "ghost@example.com", "gesture": GESTURE_A},
            headers=headers,
        )
        assert first.status_code == 401
        assert first.json()["code"] == "LOGIN_FAILED"
        second = client.post(
            "/api/auth/login",
            json={"identifier": "ghost@example.com", "gesture": GESTURE_A},
            headers=headers,
        )
        assert second.status_code == 429
        assert second.json()["code"] == "LOGIN_LOCKED"
        assert second.headers["Retry-After"] == "60"

        blocked = client.post(
            "/api/auth/login",
            json={"identifier": "ghost@example.com", "gesture": GESTURE_B},
            headers=headers,
        )
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "LOGIN_LOCKED"

        with db.get_conn() as conn:
            guards = [dict(r) for r in conn.execute("SELECT * FROM login_guards").fetchall()]
        assert len(guards) == 1
        assert guards[0]["guard_key"].startswith("ident:")
        assert guards[0]["fail_count"] == 2
        assert guards[0]["locked_until"]

        # Unknown identifiers are isolated from each other.
        other = client.post(
            "/api/auth/login",
            json={"identifier": "ghost2@example.com", "gesture": GESTURE_A},
            headers=headers,
        )
        assert other.status_code == 401
        assert other.json()["code"] == "LOGIN_FAILED"


def test_two_wrong_gestures_lock_for_60s_then_expiry_and_otp_reset_unlock(isolated_db):
    ensure_account("lock-user", email="lock@example.com", gesture=GESTURE_A)
    with TestClient(app) as client, TestClient(app) as fresh:
        first = client.post(
            "/api/auth/login", json={"identifier": "lock@example.com", "gesture": GESTURE_B}
        )
        assert first.status_code == 401
        assert first.json()["code"] == "LOGIN_FAILED"

        second = client.post(
            "/api/auth/login", json={"identifier": "lock@example.com", "gesture": GESTURE_B}
        )
        assert second.status_code == 429
        assert second.json()["code"] == "LOGIN_LOCKED"
        assert second.headers["Retry-After"] == "60"
        assert "2 次" in second.json()["detail"] and "60 秒" in second.json()["detail"]

        with db.get_conn() as conn:
            guard = dict(
                conn.execute(
                    "SELECT * FROM login_guards WHERE guard_key = 'acct:lock-user'"
                ).fetchone()
            )
        assert guard["fail_count"] == 2
        assert guard["locked_until"]

        # Correct gesture is also rejected during the lock window.
        locked = client.post(
            "/api/auth/login", json={"identifier": "lock@example.com", "gesture": GESTURE_A}
        )
        assert locked.status_code == 429
        assert locked.json()["code"] == "LOGIN_LOCKED"
        assert int(locked.headers["Retry-After"]) > 0
        assert client.cookies.get(auth.SESSION_COOKIE) is None

        # Simulate the 60-second window expiring instead of sleeping.
        past = (auth.utc_now() - timedelta(seconds=1)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE login_guards SET locked_until = ? WHERE guard_key = 'acct:lock-user'",
                (past,),
            )
            conn.commit()

        expired = client.post(
            "/api/auth/login", json={"identifier": "lock@example.com", "gesture": GESTURE_A}
        )
        assert expired.status_code == 200, expired.text
        assert expired.json()["authenticated"] is True
        assert client.get("/api/bootstrap").status_code == 200
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM login_guards WHERE guard_key = 'acct:lock-user'"
            ).fetchone()["c"] == 0

        # Lock again with two fresh failures, then use e-mail OTP reset (new gesture).
        assert client.post("/api/auth/logout").json()["ok"] is True
        wrong_again = client.post(
            "/api/auth/login", json={"identifier": "lock@example.com", "gesture": GESTURE_B}
        )
        assert wrong_again.status_code == 401
        locked_again = client.post(
            "/api/auth/login", json={"identifier": "lock@example.com", "gesture": GESTURE_B}
        )
        assert locked_again.status_code == 429
        assert locked_again.json()["code"] == "LOGIN_LOCKED"

        req = client.post(
            "/api/auth/login/request-code",
            json={"email": "lock@example.com"},
            headers={"EO-Connecting-IP": "10.54.0.1"},
        )
        assert req.status_code == 200, req.text
        dev_code = req.json()["dev_code"]
        reset = client.post(
            "/api/auth/login/verify-code",
            json={"email": "lock@example.com", "code": dev_code, "gesture": GESTURE_B},
            headers={"EO-Connecting-IP": "10.54.0.2"},
        )
        assert reset.status_code == 200, reset.text
        assert reset.json()["authenticated"] is True
        assert client.get("/api/bootstrap").status_code == 200
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM login_guards WHERE guard_key = 'acct:lock-user'"
            ).fetchone()["c"] == 0

        # A brand-new device can log in with the new gesture immediately
        # (its old gesture fails once, then the correct new gesture clears the guard).
        old_gesture = fresh.post(
            "/api/auth/login",
            json={"identifier": "lock@example.com", "gesture": GESTURE_A},
            headers={"EO-Connecting-IP": "10.54.0.3"},
        )
        assert old_gesture.status_code == 401
        new_gesture = fresh.post(
            "/api/auth/login",
            json={"identifier": "lock@example.com", "gesture": GESTURE_B},
            headers={"EO-Connecting-IP": "10.54.0.3"},
        )
        assert new_gesture.status_code == 200, new_gesture.text
        assert fresh.get("/api/bootstrap").status_code == 200


def test_weak_or_malformed_gesture_rejected_at_signup(isolated_db):
    invite = open_signup()
    with TestClient(app) as client:
        email = "weak-gesture@example.com"
        headers = {"EO-Connecting-IP": "10.52.0.1"}
        req = client.post(
            "/api/auth/signup/request-code",
            json={"email": email, "invite_code": invite},
            headers=headers,
        )
        assert req.status_code == 200, req.text
        code = req.json()["dev_code"]

        cases = [
            ([1, 2, 3, 4], "GESTURE_WEAK"),
            ([1, 3, 5, 7, 9], "GESTURE_WEAK"),  # 13579 straight-line pattern
            ([1, 2, 3], "GESTURE_INVALID"),  # too short
            ([1, 1, 5, 9], "GESTURE_INVALID"),  # repeated dot
            ([1, 5, 10, 6], "GESTURE_INVALID"),  # out of 1..9 range
        ]
        for gesture, expected_code in cases:
            resp = client.post(
                "/api/auth/signup/verify",
                json={"email": email, "invite_code": invite, "code": code, "gesture": gesture},
                headers=headers,
            )
            assert resp.status_code == 400, (gesture, resp.text)
            assert resp.json()["code"] == expected_code

        # Gesture validation happens before OTP consumption, so the same code still works.
        ok = client.post(
            "/api/auth/signup/verify",
            json={"email": email, "invite_code": invite, "code": code, "gesture": GESTURE_A},
            headers=headers,
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["account"]["status"] == "active"


def test_forgot_gesture_otp_resets_gesture_and_revokes_old_sessions(isolated_db):
    account_id = "reset-user"
    ensure_account(account_id, email="reset@example.com", gesture=GESTURE_A)

    with TestClient(app) as c1, TestClient(app) as c2, TestClient(app) as c3:
        # c1 logs in normally (server-issued session cookie); c2 holds a second
        # real session inserted through auth.create_session.
        login1 = c1.post(
            "/api/auth/login",
            json={"identifier": "reset@example.com", "gesture": GESTURE_A},
            headers={"EO-Connecting-IP": "10.53.0.1"},
        )
        assert login1.status_code == 200, login1.text
        login_cookie(c2, account_id)  # second, independent session
        assert c1.get("/api/bootstrap").status_code == 200
        assert c2.get("/api/bootstrap").status_code == 200

        req = c1.post(
            "/api/auth/login/request-code",
            json={"email": "RESET@example.com"},
            headers={"EO-Connecting-IP": "10.53.0.1"},
        )
        assert req.status_code == 200, req.text
        dev_code = req.json()["dev_code"]

        wrong_code = "000000" if dev_code != "000000" else "111111"
        bad = c1.post(
            "/api/auth/login/verify-code",
            json={"email": "reset@example.com", "code": wrong_code, "gesture": GESTURE_B},
            headers={"EO-Connecting-IP": "10.53.0.1"},
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == "OTP_INVALID"

        ver = c1.post(
            "/api/auth/login/verify-code",
            json={"email": "reset@example.com", "code": dev_code, "gesture": GESTURE_B},
            headers={"EO-Connecting-IP": "10.53.0.1"},
        )
        assert ver.status_code == 200, ver.text
        assert ver.json()["account"]["id"] == account_id

        # All previously issued sessions are revoked...
        assert c2.get("/api/bootstrap").status_code == 401
        assert c2.get("/api/auth/session").json()["authenticated"] is False
        # ...while the verify-code response carries a fresh working session.
        assert c1.get("/api/bootstrap").status_code == 200

        # Old gesture no longer works; the new one does.
        old = c3.post(
            "/api/auth/login",
            json={"identifier": "reset@example.com", "gesture": GESTURE_A},
            headers={"EO-Connecting-IP": "10.53.0.2"},
        )
        assert old.status_code == 401
        assert old.json()["code"] == "LOGIN_FAILED"

        new = c3.post(
            "/api/auth/login",
            json={"identifier": "reset@example.com", "gesture": GESTURE_B},
            headers={"EO-Connecting-IP": "10.53.0.2"},
        )
        assert new.status_code == 200, new.text
        assert c3.get("/api/bootstrap").status_code == 200


# =========================================================================
# B. E-mail canonicalization / device binding
# =========================================================================


def test_email_canonicalization_and_disposable_domains(isolated_db):
    invite = open_signup()
    with TestClient(app) as client:
        # Invalid syntax and disposable domains are rejected up-front.
        bad = client.post(
            "/api/auth/signup/request-code",
            json={"email": "not-an-email", "invite_code": invite},
        )
        assert bad.status_code == 400
        assert bad.json()["code"] == "EMAIL_INVALID"

        disposable = client.post(
            "/api/auth/signup/request-code",
            json={"email": "throwaway@mailinator.com", "invite_code": invite},
            headers={"EO-Connecting-IP": "10.60.0.1"},
        )
        assert disposable.status_code == 400
        assert disposable.json()["code"] == "DISPOSABLE_EMAIL"

        # Gmail dots, +tag and case are all equivalent.
        first = signup_via_api(
            client,
            "Alice.Smith+promo@Gmail.com",
            invite,
            ip="10.60.0.2",
            device="email-device-1",
        )
        assert first.status_code == 200, first.text
        account_id = first.json()["account"]["id"]
        with db.get_conn() as conn:
            row = dict(
                conn.execute(
                    "SELECT email, email_canonical FROM accounts WHERE id = ?", (account_id,)
                ).fetchone()
            )
        assert row["email"] == "alice.smith+promo@gmail.com"
        assert row["email_canonical"] == "alicesmith@gmail.com"

        for idx, variant in enumerate(
            ("alicesmith@gmail.com", "ALICE.SMITH+other@GMAIL.COM", "alice.smith@gmail.com")
        ):
            dup = client.post(
                "/api/auth/signup/request-code",
                json={"email": variant, "invite_code": invite},
                headers={"EO-Connecting-IP": f"10.60.1.{idx + 1}"},
            )
            assert dup.status_code == 409, (variant, dup.text)
            assert dup.json()["code"] == "EMAIL_TAKEN"

        # +tag and case behave the same outside Gmail (dots are significant there).
        second = signup_via_api(
            client, "Bob+promo@Example.com", invite, ip="10.60.2.1", device="email-device-2"
        )
        assert second.status_code == 200, second.text
        with db.get_conn() as conn:
            bob = dict(
                conn.execute(
                    "SELECT email_canonical FROM accounts WHERE id = ?",
                    (second.json()["account"]["id"],),
                ).fetchone()
            )
        assert bob["email_canonical"] == "bob@example.com"

        dup_bob = client.post(
            "/api/auth/signup/request-code",
            json={"email": "BOB@example.com", "invite_code": invite},
            headers={"EO-Connecting-IP": "10.60.2.2"},
        )
        assert dup_bob.status_code == 409
        assert dup_bob.json()["code"] == "EMAIL_TAKEN"

        # No ghost accounts were created by rejected requests.
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 2
            assert conn.execute("SELECT COUNT(*) AS c FROM trial_seats WHERE account_id IS NOT NULL").fetchone()["c"] == 2


def test_device_cookie_blocks_second_trial_signup(isolated_db):
    invite = open_signup()
    with TestClient(app) as client:
        first = signup_via_api(
            client,
            "device-one@example.com",
            invite,
            ip="10.61.0.1",
            device="shared-device-token",
        )
        assert first.status_code == 200, first.text
        assert first.json()["account"]["status"] == "active"

        # Same device cookie, different e-mail/IP → rejected.
        reused = signup_via_api(
            client,
            "device-two@example.com",
            invite,
            ip="10.61.0.2",
            device="shared-device-token",
            request_only=True,
        )
        assert reused.status_code == 409, reused.text
        assert reused.json()["code"] == "DEVICE_USED"

        # Switching the device cookie unblocks the same e-mail.
        second = signup_via_api(
            client,
            "device-two@example.com",
            invite,
            ip="10.61.0.2",
            device="fresh-device-token",
        )
        assert second.status_code == 200, second.text
        assert second.json()["account"]["seat_no"] == 2

    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 2
        assert conn.execute("SELECT COUNT(*) AS c FROM trial_seats WHERE account_id IS NOT NULL").fetchone()["c"] == 2


# =========================================================================
# C. 20 trial seats (sequential + concurrent)
# =========================================================================


def test_twenty_trial_seats_then_21st_signup_is_seat_full(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_REVIEW_ON_SHARED_IP", "0")
    invite = open_signup()
    seat_numbers: list[int] = []
    with TestClient(app) as client:
        for i in range(20):
            email = f"seat-user-{i:02d}@example.com"
            ip = f"10.20.{i // 10}.{i % 10 + 1}"
            resp = signup_via_api(
                client,
                email,
                invite,
                gesture=GESTURE_A,
                ip=ip,
                device=f"seat-device-{i:02d}",
            )
            assert resp.status_code == 200, (i, resp.text)
            account = resp.json()["account"]
            assert account["status"] == "active", (i, account)
            seat_numbers.append(account["seat_no"])

        assert sorted(seat_numbers) == list(range(1, 21))
        trial = client.get("/api/trial/status").json()["trial"]
        assert trial["seats_taken"] == 20
        assert trial["seats_remaining"] == 0
        assert trial["signup_open"] is False  # open flag AND remaining > 0

        overflow = signup_via_api(
            client,
            "seat-user-21@example.com",
            invite,
            ip="10.20.2.1",
            device="seat-device-21",
            request_only=True,
        )
        assert overflow.status_code == 409, overflow.text
        assert overflow.json()["code"] == "SEAT_FULL"

    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 20
        used = conn.execute(
            "SELECT COUNT(*) AS c, COUNT(DISTINCT account_id) AS d "
            "FROM trial_seats WHERE account_id IS NOT NULL"
        ).fetchone()
        assert used["c"] == 20 and used["d"] == 20


def test_concurrent_signup_never_exceeds_twenty_seats(isolated_db, monkeypatch):
    """24 threads race for the last seats through auth.redeem_signup (real txn path)."""
    monkeypatch.setenv("ITALK_REVIEW_ON_SHARED_IP", "0")
    invite = open_signup()

    emails = [f"race-user-{i:02d}@example.com" for i in range(24)]
    otp_codes: dict[str, str] = {}
    for email in emails:
        _, canonical = auth.canonicalize_email(email)
        otp_codes[email] = auth.issue_otp(canonical, "signup")

    def attempt(index: int) -> tuple[str, str]:
        email = emails[index]
        try:
            account = auth.redeem_signup(
                email,
                invite,
                otp_codes[email],
                GESTURE_A,
                auth.hash_ip(f"10.30.{index // 10}.{index % 10 + 1}"),
                auth.hash_device(f"race-device-{index:02d}"),
            )
            return ("ok", account["id"])
        except ApiError as exc:
            return ("error", exc.code)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(24)))

    successes = [value for kind, value in results if kind == "ok"]
    failures = [value for kind, value in results if kind == "error"]
    assert len(successes) == 20, results
    assert failures.count("SEAT_FULL") == 4, results
    assert len(failures) == 4, results
    assert len(set(successes)) == 20

    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT seat_no, account_id FROM trial_seats WHERE account_id IS NOT NULL ORDER BY seat_no"
        ).fetchall()
        assert [r["seat_no"] for r in rows] == list(range(1, 21))
        assert sorted(r["account_id"] for r in rows) == sorted(successes)
        assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 20


# =========================================================================
# D. Shared-IP review / admin approve-reject / pending expiry
# =========================================================================


def test_shared_ip_second_account_is_pending_until_reviewed(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_REVIEW_ON_SHARED_IP", "1")
    invite = open_signup()
    with TestClient(app) as user, TestClient(app) as admin:
        login_admin(admin)

        first = signup_via_api(
            user, "shared-one@example.com", invite, ip="10.70.0.1", device="shared-dev-1"
        )
        assert first.status_code == 200, first.text
        assert first.json()["account"]["status"] == "active"
        assert first.json()["account"]["seat_no"] == 1

        second = signup_via_api(
            user, "shared-two@example.com", invite, ip="10.70.0.1", device="shared-dev-2"
        )
        assert second.status_code == 200, second.text
        second_account = second.json()["account"]
        assert second_account["status"] == "pending_review"
        assert isinstance(second_account["flags"], dict)
        assert second_account["flags"].get("shared_ip") is True
        pending_id = second_account["id"]

        blocked = user.get("/api/bootstrap")
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "PENDING_REVIEW"
        assert user.get("/api/auth/session").json()["account"]["status"] == "pending_review"

        overview = admin.get("/api/admin/overview").json()
        assert overview["pending_count"] == 1
        assert overview["trial"]["seats_taken"] == 2  # pending holds its seat while in review

        approved = admin.post(f"/api/admin/accounts/{pending_id}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["account"]["status"] == "active"
        assert approved.json()["trial"]["seats_taken"] == 2
        assert user.get("/api/bootstrap").status_code == 200

        # Rejecting a pending account releases its seat and revokes its session.
        third = signup_via_api(
            user, "shared-three@example.com", invite, ip="10.70.0.1", device="shared-dev-3"
        )
        assert third.status_code == 200, third.text
        assert third.json()["account"]["status"] == "pending_review"
        rejected_id = third.json()["account"]["id"]
        assert user.get("/api/bootstrap").status_code == 403

        rejected = admin.post(f"/api/admin/accounts/{rejected_id}/reject")
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["account"]["status"] == "disabled"
        assert rejected.json()["trial"]["seats_taken"] == 2
        assert user.get("/api/bootstrap").status_code == 401

        # A pending hold older than 24h is released lazily by /api/trial/status.
        fourth = signup_via_api(
            user, "shared-four@example.com", invite, ip="10.70.0.1", device="shared-dev-4"
        )
        assert fourth.status_code == 200, fourth.text
        fourth_id = fourth.json()["account"]["id"]
        assert fourth.json()["account"]["status"] == "pending_review"
        stale_created_at = (auth.utc_now() - timedelta(hours=25)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE accounts SET created_at = ? WHERE id = ?", (stale_created_at, fourth_id)
            )
            conn.commit()

        trial = user.get("/api/trial/status").json()["trial"]
        assert trial["seats_taken"] == 2
        with db.get_conn() as conn:
            stale_row = conn.execute(
                "SELECT status FROM accounts WHERE id = ?", (fourth_id,)
            ).fetchone()
            seat_row = conn.execute(
                "SELECT account_id FROM trial_seats WHERE account_id = ?", (fourth_id,)
            ).fetchone()
        assert stale_row["status"] == "disabled"
        assert seat_row is None
        assert user.get("/api/bootstrap").status_code == 401
        assert admin.get("/api/admin/overview").json()["pending_count"] == 0


# =========================================================================
# E. Guest trial
# =========================================================================


def test_guest_trial_is_once_per_device_and_never_touches_llm_or_persistence(
    isolated_db, monkeypatch
):
    llm_calls = forbid_llm(monkeypatch)
    device_token = "guest-device-1"
    with TestClient(app) as client:
        # Guest access still cannot read a logged-in account's data.
        assert client.get("/api/bootstrap").status_code == 401

        set_device(client, device_token)
        status = client.get("/api/guest/status")
        assert status.status_code == 200
        status_json = status.json()
        assert status_json["available"] is True
        assert status_json["trial"]["guest_available"] is True
        assert status_json["trial"]["seats_taken"] == 0

        started = client.post("/api/guest/start", headers={"EO-Connecting-IP": "10.80.0.1"})
        assert started.status_code == 200, started.text
        sj = started.json()
        assert sj["started"] is True
        assert sj["guest_trial_id"]
        assert sj["warmup_seconds"] == 30
        assert sj["practice_seconds"] == 90
        assert sj["notice"]
        assert sj["combo"]["warmup"]["code"]
        assert sj["combo"]["practice"]["code"]
        assert client.cookies.get(auth.SESSION_COOKIE) is None  # guest is never logged in

        # Guest endpoints never call LLM / evaluator code paths.
        assert llm_calls == []

        # No account, no seat, no practice session, no clip, no analysis usage.
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM practice_sessions").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM practice_attempts").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM trial_seats WHERE account_id IS NOT NULL").fetchone()["c"] == 0
            guest_rows = conn.execute("SELECT * FROM guest_trials").fetchall()
            assert len(guest_rows) == 1
            assert guest_rows[0]["device_hash"] == auth.hash_device(device_token)
            assert guest_rows[0]["ip_hash"] == auth.hash_ip("10.80.0.1")
            assert guest_rows[0]["completed_at"] is None
        assert list(Path(db.CLIPS_DIR).iterdir()) == []
        assert auth._usage_today()["analyses_started"] == 0

        # A device gets exactly one guest run.
        again = client.post("/api/guest/start", headers={"EO-Connecting-IP": "10.80.0.1"})
        assert again.status_code == 409
        assert again.json()["code"] == "GUEST_USED"
        assert client.get("/api/guest/status").json()["available"] is False
        assert client.get("/api/bootstrap").status_code == 401

        completed = client.post("/api/guest/complete")
        assert completed.status_code == 200 and completed.json()["ok"] is True
        with db.get_conn() as conn:
            row = conn.execute("SELECT completed_at FROM guest_trials").fetchone()
        assert row["completed_at"] is not None
        assert llm_calls == []


def test_guest_daily_ip_limit(isolated_db, monkeypatch):
    forbid_llm(monkeypatch)
    with TestClient(app) as client:
        for i in range(5):
            set_device(client, f"guest-limit-device-{i}")
            resp = client.post("/api/guest/start", headers={"EO-Connecting-IP": "10.81.0.1"})
            assert resp.status_code == 200, (i, resp.text)

        set_device(client, "guest-limit-device-6")
        blocked = client.post("/api/guest/start", headers={"EO-Connecting-IP": "10.81.0.1"})
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "RATE_LIMITED"
        assert int(blocked.headers["Retry-After"]) > 0

        # A different IP is not affected by the first IP's daily cap.
        set_device(client, "guest-limit-device-7")
        other_ip = client.post("/api/guest/start", headers={"EO-Connecting-IP": "10.81.0.2"})
        assert other_ip.status_code == 200, other_ip.text

    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM guest_trials").fetchone()["c"] == 6
        assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 0


# =========================================================================
# F. Admin API
# =========================================================================


def test_admin_api_permissions_invite_rotation_settings_and_account_lifecycle(isolated_db):
    with TestClient(app) as admin, TestClient(app) as user:
        # Anonymous admin access is 401; role checks are 403.
        assert admin.get("/api/admin/overview").status_code == 401

        login_admin(admin)
        overview = admin.get("/api/admin/overview")
        assert overview.status_code == 200, overview.text
        oj = overview.json()
        assert {"trial", "accounts", "seats", "usage_today", "pending_count"} <= set(oj)
        assert {"day", "analyses_started", "analyses_completed"} <= set(oj["usage_today"])
        assert oj["usage_today"]["analyses_started"] == 0
        admins = [a for a in oj["accounts"] if a["role"] == "admin"]
        assert len(admins) == 1
        assert admins[0]["seat_no"] is None
        assert oj["trial"]["seats_taken"] == 0

        # Rotate invite #1, then register a normal user with it.
        r1 = admin.post("/api/admin/invite/rotate", json={"expires_in_days": 7})
        assert r1.status_code == 200, r1.text
        invite1 = r1.json()["invite_code"]
        assert r1.json()["expires_at"]
        assert r1.json()["trial"]["signup_open"] is True

        signup = signup_via_api(
            user, "member@example.com", invite1, ip="10.90.0.1", device="member-device"
        )
        assert signup.status_code == 200, signup.text
        user_id = signup.json()["account"]["id"]
        assert signup.json()["account"]["seat_no"] == 1

        # A normal user cannot call any admin endpoint.
        forbidden_calls = [
            ("get", "/api/admin/overview"),
            ("post", "/api/admin/invite/rotate"),
            ("post", "/api/admin/settings"),
            ("post", f"/api/admin/accounts/{user_id}/disable"),
            ("post", f"/api/admin/accounts/{user_id}/revoke-sessions"),
        ]
        for method, path in forbidden_calls:
            resp = user.get(path) if method == "get" else user.post(path, json={})
            assert resp.status_code == 403, (method, path, resp.text)
            assert resp.json()["code"] == "ADMIN_REQUIRED"

        # Rotating the invite invalidates the old code immediately.
        r2 = admin.post("/api/admin/invite/rotate", json={"expires_in_days": 30})
        assert r2.status_code == 200, r2.text
        invite2 = r2.json()["invite_code"]
        assert invite2 != invite1

        old_invite = user.post(
            "/api/auth/signup/request-code",
            json={"email": "newbie@example.com", "invite_code": invite1},
            headers={"EO-Connecting-IP": "10.90.0.2"},
        )
        assert old_invite.status_code == 403
        assert old_invite.json()["code"] == "INVITE_INVALID"

        # settings signup_open=false blocks new OTP requests even with a valid invite.
        closed = admin.post("/api/admin/settings", json={"signup_open": False})
        assert closed.status_code == 200, closed.text
        assert closed.json()["trial"]["signup_open"] is False

        while_closed = user.post(
            "/api/auth/signup/request-code",
            json={"email": "newbie@example.com", "invite_code": invite2},
            headers={"EO-Connecting-IP": "10.90.0.2"},
        )
        assert while_closed.status_code == 403
        assert while_closed.json()["code"] == "SIGNUP_CLOSED"

        reopened = admin.post("/api/admin/settings", json={"signup_open": True})
        assert reopened.status_code == 200
        assert reopened.json()["trial"]["signup_open"] is True

        # Disable: old session dies immediately and the seat is released.
        assert admin.get("/api/admin/overview").json()["trial"]["seats_taken"] == 1
        disabled = admin.post(f"/api/admin/accounts/{user_id}/disable")
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["account"]["status"] == "disabled"
        assert disabled.json()["trial"]["seats_taken"] == 0
        assert user.get("/api/bootstrap").status_code == 401

        # Enable: the account re-occupies a seat, but the revoked session stays dead.
        enabled = admin.post(f"/api/admin/accounts/{user_id}/enable")
        assert enabled.status_code == 200, enabled.text
        assert enabled.json()["account"]["status"] == "active"
        assert enabled.json()["account"]["seat_no"] is not None
        assert enabled.json()["trial"]["seats_taken"] == 1
        assert user.get("/api/bootstrap").status_code == 401

        # A fresh login works after re-enable.
        relogin = user.post(
            "/api/auth/login",
            json={"identifier": "member@example.com", "gesture": GESTURE_A},
            headers={"EO-Connecting-IP": "10.90.0.3"},
        )
        assert relogin.status_code == 200, relogin.text
        assert relogin.json()["account"]["id"] == user_id
        assert user.get("/api/bootstrap").status_code == 200

        # Admin revoke-sessions invalidates active sessions without freeing the seat.
        revoked = admin.post(f"/api/admin/accounts/{user_id}/revoke-sessions")
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["ok"] is True
        assert user.get("/api/bootstrap").status_code == 401
        assert admin.get("/api/admin/overview").json()["trial"]["seats_taken"] == 1


# =========================================================================
# G. Attempts + LLM admission guards (all evaluators stubbed)
# =========================================================================


def test_attempt_guard_requires_attempt_and_claims_each_step_once(isolated_db, monkeypatch):
    calls = patch_analyzers(monkeypatch)
    with TestClient(app) as client:
        login_cookie(client)

        # No attempt_id → rejected before any model work.
        missing = post_warmup_analyze(client)
        assert missing.status_code == 409
        assert missing.json()["code"] == "ATTEMPT_REQUIRED"
        missing_practice = post_practice_analyze(client)
        assert missing_practice.status_code == 409
        assert missing_practice.json()["code"] == "ATTEMPT_REQUIRED"
        assert calls == []

        # /api/practice/start charges 5 energy and issues the attempt credential.
        start1 = client.post("/api/practice/start")
        assert start1.status_code == 200, start1.text
        s1 = start1.json()
        attempt1 = s1["attempt_id"]
        assert s1["started"] is True
        assert s1["energy_spent"] == 5
        assert s1["profile"]["energy"] == 0
        assert s1["attempt_expires_at"]
        assert len(s1["shop_items"]) == 2

        # First warmup succeeds; replaying the same step returns the stored result
        # (idempotent recovery after a gateway/network drop) without re-running the model.
        w1 = post_warmup_analyze(client, attempt1)
        assert w1.status_code == 200, w1.text
        assert w1.json() == {"passed": True, "stub": True, "kind": "warmup"}

        replay = post_warmup_analyze(client, attempt1)
        assert replay.status_code == 200, replay.text
        assert replay.headers.get("X-Analysis-Replay") == "1"
        assert replay.json() == w1.json()
        assert [c[0] for c in calls] == ["warmup"]

        # Top energy back up only to start a second attempt for ordering checks.
        with db.get_conn() as conn:
            conn.execute("UPDATE profiles SET energy = 5 WHERE id = ?", (db.DEFAULT_USER_ID,))
            conn.commit()
        start2 = client.post("/api/practice/start")
        assert start2.status_code == 200, start2.text
        attempt2 = start2.json()["attempt_id"]

        # Practice before warmup is rejected and does NOT consume the attempt.
        early = post_practice_analyze(client, attempt2)
        assert early.status_code == 409
        assert early.json()["code"] == "WARMUP_REQUIRED"
        assert [c[0] for c in calls] == ["warmup"]

        w2 = post_warmup_analyze(client, attempt2)
        assert w2.status_code == 200, w2.text
        p2 = post_practice_analyze(client, attempt2)
        assert p2.status_code == 200, p2.text
        assert p2.json() == {"stub": True, "kind": "practice", "session_id": "stub-session"}

        p2_again = post_practice_analyze(client, attempt2)
        assert p2_again.status_code == 200, p2_again.text
        assert p2_again.headers.get("X-Analysis-Replay") == "1"
        assert p2_again.json() == p2.json()
        assert [c[0] for c in calls] == ["warmup", "warmup", "practice"]

        with db.get_conn() as conn:
            rows = {
                r["id"]: dict(r)
                for r in conn.execute("SELECT * FROM practice_attempts").fetchall()
            }
        assert rows[attempt1]["warmup_claimed_at"] is not None
        assert rows[attempt1]["warmup_done_at"] is not None
        assert rows[attempt1]["practice_claimed_at"] is None
        assert rows[attempt2]["warmup_done_at"] is not None
        assert rows[attempt2]["practice_claimed_at"] is not None
        assert rows[attempt2]["practice_done_at"] is not None

    # Another account cannot spend someone else's attempt credential.
    with TestClient(app) as other:
        login_cookie(other, "qa-attempt-other", email="qa-attempt-other@example.com", gesture=GESTURE_C)
        stolen = post_warmup_analyze(other, attempt2)
        assert stolen.status_code == 409
        assert stolen.json()["code"] == "ATTEMPT_INVALID"
    assert [c[0] for c in calls] == ["warmup", "warmup", "practice"]


def test_expired_attempt_is_rejected(isolated_db, monkeypatch):
    calls = patch_analyzers(monkeypatch)
    with TestClient(app) as client:
        login_cookie(client)
        start = client.post("/api/practice/start")
        assert start.status_code == 200, start.text
        attempt_id = start.json()["attempt_id"]
        expired_at = (auth.utc_now() - timedelta(seconds=5)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE practice_attempts SET expires_at = ? WHERE id = ?",
                (expired_at, attempt_id),
            )
            conn.commit()

        resp = post_warmup_analyze(client, attempt_id)
        assert resp.status_code == 409
        assert resp.json()["code"] == "ATTEMPT_EXPIRED"
        assert calls == []

        with db.get_conn() as conn:
            row = dict(
                conn.execute("SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)).fetchone()
            )
        assert row["warmup_claimed_at"] is None
        assert row["warmup_done_at"] is None


def test_active_attempt_cap_blocks_second_start_without_charging(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_MAX_ACTIVE_ATTEMPTS", "1")
    with TestClient(app) as client:
        login_cookie(client)
        first = client.post("/api/practice/start")
        assert first.status_code == 200, first.text

        # Refill energy directly so a failed start would be visible as a charge.
        with db.get_conn() as conn:
            conn.execute("UPDATE profiles SET energy = 5 WHERE id = ?", (db.DEFAULT_USER_ID,))
            conn.commit()

        second = client.post("/api/practice/start")
        assert second.status_code == 409, second.text
        assert second.json()["code"] == "ATTEMPT_BUSY"
        assert int(second.headers["Retry-After"]) > 0
        assert db.get_profile()["energy"] == 5  # no energy deducted
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM practice_attempts").fetchone()["c"] == 1


def test_llm_slot_busy_returns_429_and_releases_attempt_claim(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LLM_CONCURRENCY", "1")
    monkeypatch.setenv("ITALK_LLM_WAIT_MAX_S", "0.2")
    calls = patch_analyzers(monkeypatch)
    with TestClient(app) as client:
        login_cookie(client)
        start = client.post("/api/practice/start")
        assert start.status_code == 200, start.text
        attempt_id = start.json()["attempt_id"]

        # Hold the only global LLM slot as if another request were running.
        holder = "qa-external-slot-holder"
        slot_no = llm_guard._try_acquire_slot(holder)
        assert slot_no == 1

        busy = post_warmup_analyze(client, attempt_id)
        assert busy.status_code == 429, busy.text
        assert busy.json()["code"] == "LLM_BUSY"
        assert int(busy.headers["Retry-After"]) > 0
        assert calls == []

        # Claim happens before the slot wait, so it must be released on timeout.
        with db.get_conn() as conn:
            row = dict(
                conn.execute("SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)).fetchone()
            )
        assert row["warmup_claimed_at"] is None
        assert row["warmup_done_at"] is None
        # No daily budget was consumed while the request was merely queued.
        assert auth._usage_today()["analyses_started"] == 0
        # The external holder still owns the slot.
        assert llm_guard._try_acquire_slot("second-intruder") is None

        # Freeing the slot makes the same attempt retryable.
        llm_guard.release_llm_slot(slot_no, holder)
        retried = post_warmup_analyze(client, attempt_id)
        assert retried.status_code == 200, retried.text
        assert [c[0] for c in calls] == ["warmup"]
        usage = auth._usage_today()
        assert usage["analyses_started"] == 1
        assert usage["analyses_completed"] == 1


def test_daily_budget_exhaustion_is_503_and_usage_is_accounted(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_DAILY_ANALYSIS_BUDGET", "1")
    calls = patch_analyzers(monkeypatch)
    with TestClient(app) as client:
        login_cookie(client)
        start = client.post("/api/practice/start")
        assert start.status_code == 200, start.text
        attempt_id = start.json()["attempt_id"]

        warmup = post_warmup_analyze(client, attempt_id)
        assert warmup.status_code == 200, warmup.text
        usage = auth._usage_today()
        assert usage["analyses_started"] == 1
        assert usage["analyses_completed"] == 1

        # Second analysis is rejected before the model stub is invoked.
        practice = post_practice_analyze(client, attempt_id)
        assert practice.status_code == 503, practice.text
        assert practice.json()["code"] == "DAILY_BUDGET_EXHAUSTED"
        assert [c[0] for c in calls] == ["warmup"]
        usage = auth._usage_today()
        assert usage["analyses_started"] == 1
        assert usage["analyses_completed"] == 1

        # Claim was rolled back so the practice step can be retried later.
        with db.get_conn() as conn:
            row = dict(
                conn.execute("SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)).fetchone()
            )
        assert row["warmup_done_at"] is not None
        assert row["practice_claimed_at"] is None
        assert row["practice_done_at"] is None

        # Raising the budget lets the very same attempt complete the practice step.
        monkeypatch.setenv("ITALK_DAILY_ANALYSIS_BUDGET", "2")
        retried = post_practice_analyze(client, attempt_id)
        assert retried.status_code == 200, retried.text
        assert [c[0] for c in calls] == ["warmup", "practice"]
        usage = auth._usage_today()
        assert usage["analyses_started"] == 2
        assert usage["analyses_completed"] == 2
        with db.get_conn() as conn:
            done = dict(
                conn.execute("SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)).fetchone()
            )
        assert done["practice_done_at"] is not None


def test_user_daily_analysis_limit_returns_429_without_spending_budget(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_USER_DAILY_ANALYSES", "1")
    calls = patch_analyzers(monkeypatch)
    with TestClient(app) as client:
        login_cookie(client)
        start = client.post("/api/practice/start")
        assert start.status_code == 200, start.text
        attempt_id = start.json()["attempt_id"]

        warmup = post_warmup_analyze(client, attempt_id)
        assert warmup.status_code == 200, warmup.text
        practice = post_practice_analyze(client, attempt_id)
        assert practice.status_code == 429, practice.text
        assert practice.json()["code"] == "USER_DAILY_LIMIT"
        assert [c[0] for c in calls] == ["warmup"]

        usage = auth._usage_today()
        assert usage["analyses_started"] == 1  # daily budget not consumed on refusal
        assert usage["analyses_completed"] == 1
        with db.get_conn() as conn:
            row = dict(
                conn.execute("SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)).fetchone()
            )
        assert row["practice_claimed_at"] is None  # claim released
        assert row["practice_done_at"] is None


def test_analysis_timeout_returns_504_and_releases_attempt_claim(isolated_db, monkeypatch):
    calls = patch_analyzers(monkeypatch, sleep_s=0.3)
    monkeypatch.setattr(app_main, "_analysis_timeout_s", lambda: 0.05)
    with TestClient(app) as client:
        login_cookie(client)
        start = client.post("/api/practice/start")
        assert start.status_code == 200, start.text
        attempt_id = start.json()["attempt_id"]

        timed_out = post_warmup_analyze(client, attempt_id)
        assert timed_out.status_code == 504, timed_out.text
        assert "超时" in timed_out.json()["detail"]
        assert [c[0] for c in calls] == ["warmup"]  # stub was cancelled mid-flight

        with db.get_conn() as conn:
            row = dict(
                conn.execute(
                    "SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)
                ).fetchone()
            )
        assert row["warmup_claimed_at"] is None  # claim released on cancellation
        assert row["warmup_done_at"] is None
        usage = auth._usage_today()
        assert usage["analyses_started"] == 1
        assert usage["analyses_completed"] == 0
        failed = client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "warmup"}
        )
        assert failed.status_code == 200
        assert failed.json()["status"] == "failed"
        assert failed.json()["code"] == "TIMEOUT_504"

        # After the timeout budget is restored, the same attempt is retryable.
        monkeypatch.setattr(app_main, "_analysis_timeout_s", lambda: 5.0)
        retried = post_warmup_analyze(client, attempt_id)
        assert retried.status_code == 200, retried.text
        with db.get_conn() as conn:
            row = dict(
                conn.execute(
                    "SELECT * FROM practice_attempts WHERE id = ?", (attempt_id,)
                ).fetchone()
            )
        assert row["warmup_done_at"] is not None
        assert [c[0] for c in calls] == ["warmup", "warmup"]
        assert auth._usage_today()["analyses_completed"] == 1
        recovered = client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "warmup"}
        )
        assert recovered.json()["status"] == "done"
        assert recovered.json()["result"] == {"passed": True, "stub": True, "kind": "warmup"}


def test_analysis_result_recovery_endpoint_and_idempotent_retry(isolated_db, monkeypatch):
    """A gateway drop can strand a finished result; recover it by attempt_id.

    Also covers: running marker → 409 ANALYSIS_RUNNING, stale running rows,
    owner isolation, invalid kind, and replay without a second model call.
    """
    calls = patch_analyzers(monkeypatch)

    # Unauthenticated result lookup is rejected.
    with TestClient(app) as anon:
        unauth = anon.get(
            "/api/analysis/result", params={"attempt_id": "whatever", "kind": "practice"}
        )
        assert unauth.status_code == 401

    with TestClient(app) as client:
        login_cookie(client)
        assert client.get(
            "/api/analysis/result", params={"attempt_id": "missing", "kind": "practice"}
        ).json() == {"status": "none"}

        start = client.post("/api/practice/start")
        assert start.status_code == 200, start.text
        attempt_id = start.json()["attempt_id"]

        warmup = post_warmup_analyze(client, attempt_id)
        assert warmup.status_code == 200, warmup.text
        warmup_lookup = client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "warmup"}
        )
        assert warmup_lookup.headers.get("cache-control") == "no-store"
        assert warmup_lookup.json()["status"] == "done"
        assert warmup_lookup.json()["result"] == warmup.json()

        # A concurrently running practice analysis rejects duplicates with a
        # recoverable code instead of consuming the attempt or rerunning the model.
        db.mark_analysis_result_running(attempt_id, "practice", db.DEFAULT_USER_ID)
        running = post_practice_analyze(client, attempt_id)
        assert running.status_code == 409, running.text
        assert running.json()["code"] == "ANALYSIS_RUNNING"
        assert [c[0] for c in calls] == ["warmup"]
        assert client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "practice"}
        ).json() == {"status": "running"}

        # A killed serverless invocation cannot stay "running" forever; stale
        # markers surface as failed and do not block a retry.
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE analysis_results SET updated_at = ? WHERE attempt_id = ? AND kind = 'practice'",
                ("2020-01-01T00:00:00", attempt_id),
            )
            conn.commit()
        stale = client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "practice"}
        )
        assert stale.json()["status"] == "failed"
        assert stale.json()["code"] == "STALE_RUNNING"

        practice = post_practice_analyze(client, attempt_id)
        assert practice.status_code == 200, practice.text
        assert [c[0] for c in calls] == ["warmup", "practice"]
        stored = client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "practice"}
        )
        assert stored.json()["status"] == "done"
        assert stored.json()["result"] == practice.json()

        replay = post_practice_analyze(client, attempt_id)
        assert replay.status_code == 200, replay.text
        assert replay.headers.get("X-Analysis-Replay") == "1"
        assert replay.json() == practice.json()
        assert [c[0] for c in calls] == ["warmup", "practice"]  # no duplicate model run

        bad_kind = client.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "other"}
        )
        assert bad_kind.status_code == 400
        assert bad_kind.json()["code"] == "INVALID_ANALYSIS_KIND"

    # Another account cannot read or replay someone else's stored result.
    with TestClient(app) as other:
        login_cookie(
            other, "qa-result-other", email="qa-result-other@example.com", gesture=GESTURE_C
        )
        stolen_lookup = other.get(
            "/api/analysis/result", params={"attempt_id": attempt_id, "kind": "practice"}
        )
        assert stolen_lookup.json() == {"status": "none"}
        stolen_submit = post_practice_analyze(other, attempt_id)
        assert stolen_submit.status_code == 409
        assert stolen_submit.json()["code"] == "ATTEMPT_INVALID"
    assert [c[0] for c in calls] == ["warmup", "practice"]

    # Saves prune result rows older than 48h so the recovery table stays bounded.
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO analysis_results(attempt_id, kind, user_id, status, result_json, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                "attempt-old-48h",
                "practice",
                db.DEFAULT_USER_ID,
                "done",
                '{"old":true}',
                "2020-01-01T00:00:00",
                "2020-01-01T00:00:00",
            ),
        )
        conn.commit()
    db.save_analysis_result("attempt-cleanup", "practice", db.DEFAULT_USER_ID, {"cleanup": True})
    assert db.get_analysis_result("attempt-old-48h", "practice", db.DEFAULT_USER_ID) is None
    assert db.get_analysis_result("attempt-cleanup", "practice", db.DEFAULT_USER_ID)["result"] == {
        "cleanup": True
    }


def test_test_workbench_bypass_skips_attempt_only_when_test_mode_allowed(
    isolated_db, monkeypatch
):
    calls = patch_analyzers(monkeypatch)
    bypass = {"X-iTALK-Test-Bypass": "1"}
    with TestClient(app) as client:
        login_cookie(client)
        # Test mode on: a logged-in account can analyze without an attempt.
        w = post_warmup_analyze(client, headers=bypass)
        assert w.status_code == 200, w.text
        assert [c[0] for c in calls] == ["warmup"]
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM practice_attempts").fetchone()["c"] == 0

        # No header / wrong header value still requires an attempt.
        plain = post_warmup_analyze(client)
        assert plain.status_code == 409
        assert plain.json()["code"] == "ATTEMPT_REQUIRED"
        wrong = post_warmup_analyze(client, headers={"X-iTALK-Test-Bypass": "0"})
        assert wrong.status_code == 409
        assert wrong.json()["code"] == "ATTEMPT_REQUIRED"

        # Test mode off: the bypass header is ignored too.
        monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "0")
        off = post_warmup_analyze(client, headers=bypass)
        assert off.status_code == 409
        assert off.json()["code"] == "ATTEMPT_REQUIRED"
        assert [c[0] for c in calls] == ["warmup"]


def test_sandbox_test_mode_skips_attempt_and_legacy_header_is_ignored_when_disabled(
    isolated_db, monkeypatch
):
    calls = patch_analyzers(monkeypatch)
    sb_headers = {"X-iTALK-User-Id": db.TEST_SANDBOX_USER_ID}
    with TestClient(app) as client:
        assert client.get("/api/bootstrap").status_code == 401

        boot = client.get("/api/bootstrap", headers=sb_headers)
        assert boot.status_code == 200, boot.text
        assert boot.json()["test_mode"]["is_sandbox"] is True
        assert boot.json()["test_mode"]["active_user_id"] == db.TEST_SANDBOX_USER_ID

        # Test-mode sandbox: no cookie, no attempt_id, no energy charge, no attempt row.
        w = post_warmup_analyze(client, headers=sb_headers)
        assert w.status_code == 200, w.text
        p = post_practice_analyze(client, headers=sb_headers)
        assert p.status_code == 200, p.text
        assert [c[0] for c in calls] == ["warmup", "practice"]
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM practice_attempts").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 0
        assert db.get_profile(db.TEST_SANDBOX_USER_ID)["energy"] == 5

        # With test mode disabled the legacy header authenticates nothing...
        monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "0")
        off = client.get("/api/bootstrap", headers=sb_headers)
        assert off.status_code == 401
        assert off.json()["code"] == "AUTH_REQUIRED"

        # ...while a normal logged-in account still works — but /api/test/* is gated.
        login_cookie(client)
        assert client.get("/api/bootstrap").status_code == 200
        catalog = client.get("/api/test/catalog")
        assert catalog.status_code == 403


# =========================================================================
# H. Cross-account isolation
# =========================================================================


def test_cross_account_isolation_reflect_clips_and_anonymous_access(isolated_db, monkeypatch):
    with TestClient(app) as user_a, TestClient(app) as user_b, TestClient(app) as anon:
        login_cookie(user_a, "qa-user-a", email="qa-user-a@example.com", gesture=GESTURE_A)
        login_cookie(user_b, "qa-user-b", email="qa-user-b@example.com", gesture=GESTURE_B)

        clip_name = "qa_user_a_clip.wav"
        clip_bytes = b"RIFF" + b"\x00" * 2048
        (Path(db.CLIPS_DIR) / clip_name).write_bytes(clip_bytes)
        saved = db.save_practice_session(
            practice_type="M07",
            prompt_payload={"title": "A's private session"},
            transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 3000, "text": "A only"}],
            acoustic_summary={"duration_s": 3.0},
            ai_feedback={
                "scores": {"fluency": 82, "structure": 84, "presence": 86, "vocal_energy": 80},
                "pre_apology_alert": {"triggered": False},
            },
            highlight_clip_url=f"/api/clips/{clip_name}",
            improve_clip_url=None,
            user_id="qa-user-a",
        )
        session_id = saved["session_id"]

        # Clip ownership: owner 200, other user 404 (not 403, no existence leak), anonymous 401.
        own_clip = user_a.get(f"/api/clips/{clip_name}")
        assert own_clip.status_code == 200, own_clip.text
        assert own_clip.content == clip_bytes
        assert own_clip.headers["content-type"].startswith("audio/wav")
        other_clip = user_b.get(f"/api/clips/{clip_name}")
        assert other_clip.status_code == 404
        anon_clip = anon.get(f"/api/clips/{clip_name}")
        assert anon_clip.status_code == 401
        assert anon_clip.json()["code"] == "AUTH_REQUIRED"

        # Reflection ownership: B gets 404 and cannot modify A's row.
        b_reflect = user_b.post(
            f"/api/sessions/{session_id}/reflect",
            json={"reflection_good": "B was here", "reflection_next_focus": "hack"},
        )
        assert b_reflect.status_code == 404
        with db.get_conn() as conn:
            row = dict(
                conn.execute(
                    "SELECT reflection_good, reflection_next_focus FROM practice_sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
            )
        assert row["reflection_good"] is None
        assert row["reflection_next_focus"] is None

        a_reflect = user_a.post(
            f"/api/sessions/{session_id}/reflect",
            json={"reflection_good": "A 的复盘", "reflection_next_focus": "继续练习"},
        )
        assert a_reflect.status_code == 200, a_reflect.text
        assert a_reflect.json()["saved"] is True
        with db.get_conn() as conn:
            row = dict(
                conn.execute(
                    "SELECT reflection_good, reflection_next_focus FROM practice_sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
            )
        assert row["reflection_good"] == "A 的复盘"
        assert row["reflection_next_focus"] == "继续练习"

        # History is per account.
        b_sessions = user_b.get("/api/sessions").json()["sessions"]
        assert all(s["id"] != session_id for s in b_sessions)
        a_sessions = user_a.get("/api/sessions").json()["sessions"]
        assert any(s["id"] == session_id for s in a_sessions)

        # The old sandbox header must not bypass auth once test mode is off.
        monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "0")
        headers = {"X-iTALK-User-Id": db.TEST_SANDBOX_USER_ID}
        assert anon.get("/api/bootstrap", headers=headers).status_code == 401
        assert anon.get("/api/sessions", headers=headers).status_code == 401
        assert user_b.get("/api/bootstrap").status_code == 200  # cookie auth unaffected
        # Test-only catalog is not reachable for a normal user when test mode is off.
        assert user_a.get("/api/test/catalog").status_code == 403


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/bootstrap"),
        ("get", "/api/sessions"),
        ("post", "/api/practice/start"),
        ("get", "/api/weekly-report"),
        ("get", "/api/clips/whatever.wav"),
        ("get", "/api/test/catalog"),
        ("get", "/api/prompt/warmup/M01"),
        ("post", "/api/sessions/some-session/reflect"),
    ],
)
def test_business_routes_reject_anonymous_access(isolated_db, method, path):
    with TestClient(app) as client:
        if method == "get":
            resp = client.get(path)
        else:
            resp = client.post(path, json={})
        assert resp.status_code == 401, (method, path, resp.text)
        assert resp.json()["code"] == "AUTH_REQUIRED"


# =========================================================================
# I. Session TTL / revocation
# =========================================================================


def test_expired_or_logged_out_session_is_rejected(isolated_db):
    with TestClient(app) as client:
        token = login_cookie(client, gesture=GESTURE_A)
        assert client.get("/api/bootstrap").status_code == 200

        # Expire the server-side session row directly.
        past = (auth.utc_now() - timedelta(seconds=1)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            cur = conn.execute(
                "UPDATE auth_sessions SET expires_at = ? WHERE token_hash = ?",
                (past, auth.hash_session_token(token)),
            )
            conn.commit()
            assert cur.rowcount == 1

        expired = client.get("/api/bootstrap")
        assert expired.status_code == 401
        assert expired.json()["code"] == "AUTH_REQUIRED"
        assert client.get("/api/auth/session").json()["authenticated"] is False

        # A fresh session works, then logout revokes it server-side.
        token2 = login_cookie(client, gesture=GESTURE_A)
        assert client.get("/api/bootstrap").status_code == 200
        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200 and logout.json()["ok"] is True
        assert client.get("/api/bootstrap").status_code == 401
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT revoked_at FROM auth_sessions WHERE token_hash = ?",
                (auth.hash_session_token(token2),),
            ).fetchone()
        assert row["revoked_at"] is not None


# =========================================================================
# J. Local sandbox auto-login (ITALK_LOCAL_AUTO_LOGIN, local SQLite only)
# =========================================================================


def test_local_auto_login_disabled_by_default_keeps_gate(isolated_db, monkeypatch):
    monkeypatch.delenv("ITALK_LOCAL_AUTO_LOGIN", raising=False)
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess["local_auto_login"] is False
        assert sess["local_auto_login_suppressed"] is False
        assert client.get("/api/bootstrap").status_code == 401
        assert client.post("/api/auth/local-auto-login").json()["code"] == "LOCAL_AUTO_LOGIN_DISABLED"


def test_local_auto_login_enters_sandbox_without_session_or_account_row(isolated_db, monkeypatch):
    calls = patch_analyzers(monkeypatch)
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    with TestClient(app) as client:
        sess = client.get("/api/auth/session")
        assert sess.status_code == 200
        body = sess.json()
        assert body["authenticated"] is True
        assert body["is_sandbox"] is True
        assert body["is_admin"] is False
        assert body["local_auto_login"] is True
        assert body["local_auto_login_suppressed"] is False
        assert body["account"]["id"] == db.TEST_SANDBOX_USER_ID
        assert body["account"]["role"] == "user"

        boot = client.get("/api/bootstrap")
        assert boot.status_code == 200, boot.text
        bj = boot.json()
        assert bj["test_mode"]["is_sandbox"] is True
        assert bj["test_mode"]["active_user_id"] == db.TEST_SANDBOX_USER_ID
        assert bj["test_mode"]["local_auto_login"] is True

        # Test-only APIs are reachable, admin APIs stay forbidden.
        assert client.get("/api/test/catalog").status_code == 200
        admin = client.get("/api/admin/overview")
        assert admin.status_code == 403
        assert admin.json()["code"] == "ADMIN_REQUIRED"

        # Sandbox analyze works without attempt/energy and never creates an account row.
        w = post_warmup_analyze(client)
        assert w.status_code == 200, w.text
        assert [c[0] for c in calls] == ["warmup"]
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM practice_attempts").fetchone()["c"] == 0
        assert db.get_profile(db.TEST_SANDBOX_USER_ID)["energy"] == 5

        # No session cookie is issued by the auto-login path.
        assert auth.SESSION_COOKIE not in client.cookies


def test_local_auto_login_logout_opts_out_and_can_reenter(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    with TestClient(app) as client:
        assert client.get("/api/auth/session").json()["authenticated"] is True

        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200 and logout.json()["ok"] is True
        assert client.cookies.get("italk_sandbox_optout") == "1"

        # After explicit logout the landing/gate is back (auto-login suppressed).
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess["local_auto_login"] is True
        assert sess["local_auto_login_suppressed"] is True
        assert client.get("/api/bootstrap").status_code == 401

        # Re-entering the local sandbox clears the opt-out marker.
        reenter = client.post("/api/auth/local-auto-login")
        assert reenter.status_code == 200, reenter.text
        rj = reenter.json()
        assert rj["ok"] is True and rj["authenticated"] is True
        assert rj["is_sandbox"] is True
        assert client.get("/api/auth/session").json()["authenticated"] is True
        assert client.get("/api/bootstrap").status_code == 200


def test_local_auto_login_never_applies_to_production_or_pg_backend(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "1")

    # 1) production always wins, even with ALLOW_TEST_MODE=1 + LOCAL_AUTO_LOGIN=1.
    monkeypatch.setenv("ITALK_ENV", "production")
    assert app_main.test_support.is_local_auto_login_enabled() is False
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess["local_auto_login"] is False
        assert client.get("/api/bootstrap").status_code == 401
        assert client.post("/api/auth/local-auto-login").json()["code"] == "LOCAL_AUTO_LOGIN_DISABLED"

    # 2) PostgreSQL backend (EdgeOne) forces it off even when ITALK_ENV is not production.
    monkeypatch.setenv("ITALK_ENV", "local")
    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    assert app_main.test_support.is_local_auto_login_enabled() is False
    # Guard the trial lookup so this hermetic test never talks to a real PG.
    monkeypatch.setattr(app_main.auth, "get_trial_status", lambda *_a, **_k: {"seat_limit": 20, "seats_taken": 0, "seats_remaining": 20, "signup_open": False, "guest_available": True, "invite_expires_at": None})
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess["local_auto_login"] is False
        assert client.get("/api/bootstrap").status_code == 401

    # 3) Test-mode master switch off also forces it off on local SQLite.
    monkeypatch.setenv("ITALK_DB_BACKEND", "sqlite")
    monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "0")
    assert app_main.test_support.is_local_auto_login_enabled() is False
    with TestClient(app) as client:
        assert client.get("/api/auth/session").json()["authenticated"] is False
        assert client.get("/api/bootstrap").status_code == 401


def test_local_auto_login_respects_explicit_account_session(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    with TestClient(app) as client:
        login_cookie(client, "qa-real-user", email="qa-real-user@example.com", gesture=GESTURE_A)
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is True
        assert sess["is_sandbox"] is False
        assert sess["account"]["id"] == "qa-real-user"
        # A real session still sees its own data, not the sandbox.
        boot = client.get("/api/bootstrap").json()
        assert boot["test_mode"]["is_sandbox"] is False
        assert boot["test_mode"]["active_user_id"] == "qa-real-user"
        assert sess["local_auto_login"] is True


# =========================================================================
# K. Local sandbox admin (ITALK_LOCAL_SANDBOX_ADMIN, local SQLite only)
# =========================================================================


def test_local_sandbox_admin_disabled_by_default(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    monkeypatch.delenv("ITALK_LOCAL_SANDBOX_ADMIN", raising=False)
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["is_sandbox"] is True
        assert sess["is_admin"] is False
        assert sess["account"]["role"] == "user"
        denied = client.get("/api/admin/overview")
        assert denied.status_code == 403
        assert denied.json()["code"] == "ADMIN_REQUIRED"


def test_local_sandbox_admin_can_open_admin_api_without_account_row(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    monkeypatch.setenv("ITALK_LOCAL_SANDBOX_ADMIN", "1")
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is True
        assert sess["is_sandbox"] is True
        assert sess["is_admin"] is True
        assert sess["account"]["role"] == "admin"
        assert sess["account"]["id"] == db.TEST_SANDBOX_USER_ID
        assert sess["account"]["flags"].get("sandbox") is True
        assert sess["account"]["flags"].get("local_sandbox_admin") is True

        boot = client.get("/api/bootstrap").json()
        assert boot["test_mode"]["is_sandbox"] is True
        assert boot["test_mode"]["local_sandbox_admin"] is True

        overview = client.get("/api/admin/overview")
        assert overview.status_code == 200, overview.text
        oj = overview.json()
        assert {"trial", "accounts", "seats", "pending_count"} <= set(oj)
        # The virtual sandbox admin never appears in accounts and holds no seat.
        assert all(a["id"] != db.TEST_SANDBOX_USER_ID for a in oj["accounts"])
        assert oj["trial"]["seats_taken"] == 0
        with db.get_conn() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM accounts WHERE id = ?", (db.TEST_SANDBOX_USER_ID,)
            ).fetchone()["c"] == 0
        assert client.get("/api/admin/logs").status_code == 200

        # Mutating admin actions work (invite rotation / signup toggle).
        rot = client.post("/api/admin/invite/rotate", json={"expires_in_days": 7})
        assert rot.status_code == 200, rot.text
        assert rot.json()["invite_code"].startswith("ITALK-")
        toggle = client.post("/api/admin/settings", json={"signup_open": True})
        assert toggle.status_code == 200, toggle.text
        assert toggle.json()["trial"]["signup_open"] is True

        # Sandbox admin still cannot be targeted as a DB account.
        missing = client.post(f"/api/admin/accounts/{db.TEST_SANDBOX_USER_ID}/disable")
        assert missing.status_code == 404
        assert missing.json()["code"] == "ACCOUNT_NOT_FOUND"


def test_local_sandbox_admin_header_mapping_also_gets_admin(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_SANDBOX_ADMIN", "1")
    sb_headers = {"X-iTALK-User-Id": db.TEST_SANDBOX_USER_ID}
    with TestClient(app) as client:
        sess = client.get("/api/auth/session", headers=sb_headers).json()
        assert sess["is_admin"] is True
        assert sess["is_sandbox"] is True
        assert client.get("/api/admin/overview", headers=sb_headers).status_code == 200
        # Without the header (and without auto-login) admin stays closed.
        assert client.get("/api/admin/overview").status_code == 401


def test_local_sandbox_admin_never_applies_to_production_pg_or_test_mode_off(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    monkeypatch.setenv("ITALK_LOCAL_SANDBOX_ADMIN", "1")
    monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "1")

    # 1) production always wins.
    monkeypatch.setenv("ITALK_ENV", "production")
    assert app_main.test_support.is_local_sandbox_admin_enabled() is False
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess.get("is_admin") is not True
        admin = client.get("/api/admin/overview")
        assert admin.status_code in (401, 403)

    # 2) PG backend forces it off even when ITALK_ENV is not production.
    monkeypatch.setenv("ITALK_ENV", "local")
    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    assert app_main.test_support.is_local_sandbox_admin_enabled() is False
    monkeypatch.setattr(
        app_main.auth,
        "get_trial_status",
        lambda *_a, **_k: {"seat_limit": 20, "seats_taken": 0, "seats_remaining": 20, "signup_open": False, "guest_available": True, "invite_expires_at": None},
    )
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess.get("is_admin") is not True

    # 3) test-mode master switch off also forces it off on local SQLite.
    monkeypatch.setenv("ITALK_DB_BACKEND", "sqlite")
    monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "0")
    assert app_main.test_support.is_local_sandbox_admin_enabled() is False
    with TestClient(app) as client:
        sess = client.get("/api/auth/session").json()
        assert sess["authenticated"] is False
        assert sess.get("is_admin") is not True
        assert client.get("/api/admin/overview").status_code == 401


def test_local_sandbox_admin_reenter_route_reports_admin(isolated_db, monkeypatch):
    monkeypatch.setenv("ITALK_LOCAL_AUTO_LOGIN", "1")
    monkeypatch.setenv("ITALK_LOCAL_SANDBOX_ADMIN", "1")
    with TestClient(app) as client:
        assert client.get("/api/auth/session").json()["is_admin"] is True
        assert client.post("/api/auth/logout").json()["ok"] is True
        reenter = client.post("/api/auth/local-auto-login")
        assert reenter.status_code == 200, reenter.text
        rj = reenter.json()
        assert rj["is_admin"] is True
        assert rj["account"]["role"] == "admin"
        assert client.get("/api/admin/overview").status_code == 200
