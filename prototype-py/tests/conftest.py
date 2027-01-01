"""Pytest bootstrap for the iTALK prototype test-suite.

The repository-level ``.env`` now carries local ``ITALK_*`` defaults (test mode,
admin bootstrap, ...).  ``model_selection._load_dotenv()`` uses
``override=False`` and is imported by ``app.ai_clients``, so these values must
be written to ``os.environ`` *before* any test module imports the app.

This module is loaded by pytest before test modules are imported.  The autouse
fixture below re-applies the same baseline for every test so an env change in
one test (or a local ``.env``) can never leak into another.
"""

from __future__ import annotations

import os

import pytest

# Keep this dict in sync with the notes in iTALK_User_System_Design.md.
BASE_TEST_ENV = {
    # Deterministic local auth / test-mode switches
    "ITALK_ENV": "test",
    "ITALK_DB_BACKEND": "sqlite",
    "ITALK_CLIP_STORAGE": "local",
    "ITALK_ALLOW_TEST_MODE": "1",
    "ITALK_TEST_MODE": "0",
    # Local sandbox skip-login must stay OFF in the hermetic baseline so the
    # "anonymous → 401 AUTH_REQUIRED" assertions keep meaning what they say.
    "ITALK_LOCAL_AUTO_LOGIN": "0",
    "ITALK_LOCAL_SANDBOX_ADMIN": "0",
    "ITALK_DEV_ECHO_OTP": "1",
    "ITALK_LOCAL_ADMIN_BOOTSTRAP": "0",
    "ITALK_ADMIN_JZ_BOOTSTRAP": "0",
    "RESEND_API_KEY": "",
    # Local admin 2-step token: override .env's ADMIN_TOKEN and blank the
    # ITALK_* fallback so the real local secret can never leak into a test.
    "ADMIN_TOKEN": "qa-admin-token",
    "ITALK_ADMIN_TOKEN": "",
    "ITALK_SECRET_KEY": "italk-test-secret-key",
    "ITALK_GESTURE_PEPPER": "italk-test-gesture-pepper",
    "ITALK_IP_HASH_SECRET": "italk-test-ip-hash-secret",
    "ITALK_COOKIE_SECURE": "0",
    "ITALK_PUBLIC_ORIGIN": "",
    # Generous defaults so legacy E2E tests are not blocked by trial guards.
    # Limit-specific tests override these with monkeypatch.setenv(...).
    "ITALK_USER_DAILY_ANALYSES": "999",
    "ITALK_DAILY_ANALYSIS_BUDGET": "999",
    "ITALK_MAX_ACTIVE_ATTEMPTS": "999",
    "ITALK_LLM_CONCURRENCY": "2",
    "ITALK_LLM_WAIT_MAX_S": "1",
    "ITALK_LLM_SLOT_TTL_S": "120",
    "ITALK_ATTEMPT_TTL_S": "900",
    "ITALK_SESSION_TTL_DAYS": "30",
    "ITALK_REVIEW_ON_SHARED_IP": "1",
    "ITALK_GUEST_MAX_PER_IP_DAY": "5",
    # Never attempt real SMTP delivery from tests.
    "ITALK_SMTP_HOST": "",
    "ITALK_SMTP_PORT": "465",
    "ITALK_SMTP_USER": "",
    "ITALK_SMTP_PASSWORD": "",
    "ITALK_MAIL_FROM": "",
}

# Apply at conftest import time (before test modules import app.*).
for _key, _value in BASE_TEST_ENV.items():
    os.environ[_key] = _value


@pytest.fixture(autouse=True)
def _baseline_test_env(monkeypatch):
    """Reset every test to the deterministic baseline; tests opt out explicitly."""
    for key, value in BASE_TEST_ENV.items():
        monkeypatch.setenv(key, value)
    yield


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Point ``db.DB_PATH`` / ``db.CLIPS_DIR`` at a fresh per-test SQLite DB."""
    from app import db

    db_path = tmp_path / "italk_test.db"
    clips_dir = tmp_path / "clips"
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(db, "CLIPS_DIR", clips_dir)
    db.ensure_dirs()
    db.init_db()
    return {"db_path": db_path, "clips_dir": clips_dir}
