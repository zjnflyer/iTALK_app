"""Unit & integration tests for EdgeOne Makers migration components.

All tests are hermetic: Resend, PostgreSQL Data API, and Blob bridge HTTP
calls are intercepted via monkeypatched httpx clients/helpers.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import auth, db, llm_guard, mailer, pg_auth, pg_client, pg_db, pg_llm_guard, storage
from app.errors import ApiError
from app.main import app


# =========================================================================
# 1. Resend REST API mailer
# =========================================================================


def test_resend_mailer_sends_expected_request_and_headers(monkeypatch):
    monkeypatch.setenv("ITALK_ENV", "production")
    monkeypatch.setenv("ITALK_DEV_ECHO_OTP", "1")  # Must be forced off in production
    monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "1")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key_123")
    monkeypatch.setenv("ITALK_MAIL_FROM", "iTALK <noreply@mail.italk.junnianzheng.cc>")
    monkeypatch.setenv("ITALK_SMTP_HOST", "smtp.ignored.example.com")

    assert mailer.dev_echo_enabled() is False
    assert mailer.active_transport() == "resend"

    captured: dict[str, Any] = {}

    def fake_post(url, *, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers or {}
        captured["json"] = json or {}
        captured["timeout"] = timeout
        return httpx.Response(200, json={"id": "msg_abc"})

    monkeypatch.setattr(httpx, "post", fake_post)
    mailer.send_verification_code("user@example.com", "482913", "signup")

    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["headers"]["Authorization"] == "Bearer re_test_key_123"
    assert captured["headers"]["Content-Type"] == "application/json"
    assert captured["headers"].get("User-Agent") == "iTALK/1.0"
    assert captured["json"]["from"] == "iTALK <noreply@mail.italk.junnianzheng.cc>"
    assert captured["json"]["to"] == ["user@example.com"]
    assert "482913" in captured["json"]["subject"]
    assert "482913" in captured["json"]["text"]
    assert "482913" in captured["json"]["html"]


def test_resend_mailer_maps_http_error_without_leaking_secret(monkeypatch):
    monkeypatch.setenv("ITALK_ENV", "production")
    monkeypatch.setenv("RESEND_API_KEY", "re_super_secret")
    monkeypatch.setenv("ITALK_MAIL_FROM", "iTALK <noreply@mail.italk.junnianzheng.cc>")

    def fake_post(url, **kwargs):
        return httpx.Response(429, json={"message": "Daily quota exceeded"})

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(ApiError) as excinfo:
        mailer.send_verification_code("user@example.com", "123456", "reset")
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "MAIL_SEND_FAILED"
    assert "re_super_secret" not in excinfo.value.detail


def test_mailer_unavailable_when_nothing_configured(monkeypatch):
    monkeypatch.setenv("ITALK_ENV", "production")
    monkeypatch.setenv("RESEND_API_KEY", "")
    monkeypatch.setenv("ITALK_SMTP_HOST", "")
    monkeypatch.setenv("ITALK_MAIL_FROM", "")
    assert mailer.active_transport() == "none"
    with pytest.raises(ApiError) as excinfo:
        mailer.send_verification_code("user@example.com", "123456", "signup")
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "MAIL_UNAVAILABLE"


# =========================================================================
# 2. pg_client URL normalization & headers
# =========================================================================


def test_pg_client_url_normalization():
    assert pg_client.normalize_rest_url("https://demo.pg.edgeone.site") == "https://demo.pg.edgeone.site/rest/v1"
    assert pg_client.normalize_rest_url("https://demo.pg.edgeone.site/") == "https://demo.pg.edgeone.site/rest/v1"
    assert pg_client.normalize_rest_url("https://demo.pg.edgeone.site/rest/v1") == "https://demo.pg.edgeone.site/rest/v1"
    assert pg_client.normalize_rest_url("https://demo.pg.edgeone.site/rest/v1/") == "https://demo.pg.edgeone.site/rest/v1"


def test_pg_client_rpc_and_health_check(monkeypatch):
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_test_123")
    calls: list[tuple[str, str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url), dict(request.headers)))
        if request.url.path.endswith("/rpc/rpc_bump_rate_limit"):
            return httpx.Response(200, json=3)
        if request.url.path.endswith("/trial_config"):
            return httpx.Response(200, json={"id": 1, "signup_open": 0})
        if request.url.path.endswith("/trial_seats"):
            return httpx.Response(200, json=[{"seat_no": 1}], headers={"Content-Range": "0-0/20"})
        return httpx.Response(404)

    orig_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: orig_client(transport=httpx.MockTransport(handler), **kw),
    )

    assert pg_client.rpc("rpc_bump_rate_limit", {"p_bucket": "b", "p_window_start": "w"}) == 3
    status = pg_client.health_check()
    assert status == {"ok": True, "trial_config_present": True, "seats_total": 20}
    assert calls[0][1] == "https://demo.pg.edgeone.site/rest/v1/rpc/rpc_bump_rate_limit"
    assert calls[0][2]["apikey"] == "sk_test_123"
    assert calls[0][2]["authorization"] == "Bearer sk_test_123"


def test_edgeone_json_uses_current_max_duration_and_regions_schema():
    """Pin the current Makers schema: top-level maxDuration + regions.overseas.

    Legacy cloudFunctions.python.maxDuration / cloudFunctions.overseasRegions are
    still mapped by the CLI but emit deprecation warnings; root-level
    overseasRegions is invalid and silently ignored.
    """
    from pathlib import Path

    cfg = json.loads((Path(__file__).resolve().parents[2] / "edgeone.json").read_text())
    cf = cfg["cloudFunctions"]
    assert cf["maxDuration"] == 120
    assert cf["regions"]["overseas"] == ["ap-singapore"]
    assert "python" not in cf  # legacy nested runtime config is deprecated
    assert "overseasRegions" not in cf
    assert "overseasRegions" not in cfg


# =========================================================================
# 3. pg_auth / pg_llm_guard / pg_db backend delegation smoke tests
# =========================================================================


def test_pg_backend_flag_switch(monkeypatch):
    monkeypatch.setenv("ITALK_DB_BACKEND", "sqlite")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")
    assert db.is_pg_backend() is False

    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    assert db.is_pg_backend() is True


def test_pg_auth_redeem_signup_error_mapping_and_login_guard(monkeypatch):
    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")

    monkeypatch.setattr(pg_auth, "bump_rate", lambda b, w: (1, 60))
    monkeypatch.setattr(pg_client, "rpc", lambda fn, payload=None: {"ok": False, "code": "SEAT_FULL"})

    with pytest.raises(ApiError) as excinfo:
        auth.redeem_signup("a@example.com", "ITALK-abc", "123456", [1, 5, 9, 6], "ip", "dev")
    assert excinfo.value.status_code == 409
    assert excinfo.value.code == "SEAT_FULL"

    monkeypatch.setattr(
        pg_client,
        "rpc",
        lambda fn, payload=None: {
            "locked": True,
            "locked_until": auth.iso(auth.utc_now().replace(microsecond=0)),
            "fail_count": 2,
        }
        if fn == "rpc_record_login_failure"
        else None,
    )
    locked, retry = pg_auth._record_login_failure("acct:u1")
    assert locked is True
    assert retry >= 1


def test_pg_llm_guard_attempt_and_slot_rpc(monkeypatch):
    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")

    monkeypatch.setattr(
        pg_client,
        "rpc",
        lambda fn, payload=None: {"ok": False, "code": "ATTEMPT_BUSY"}
        if fn == "rpc_start_practice_attempt"
        else (1 if fn == "rpc_acquire_llm_slot" else True),
    )
    with pytest.raises(ApiError) as excinfo:
        llm_guard.start_practice_attempt("u1")
    assert excinfo.value.status_code == 409
    assert excinfo.value.code == "ATTEMPT_BUSY"

    assert pg_llm_guard.try_acquire_slot("holder-1") == 1
    assert pg_llm_guard.consume_daily_budget() is True


def test_pg_db_owns_clip_and_profile(monkeypatch):
    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")

    monkeypatch.setattr(pg_client, "select", lambda table, params=None, single=False: [{"id": "s1"}] if table == "practice_sessions" else None)
    assert db.user_owns_clip("u1", "hi_abc.wav") is True

    monkeypatch.setattr(pg_client, "select", lambda table, params=None, single=False: [])
    assert db.user_owns_clip("u2", "hi_abc.wav") is False


def test_pg_analysis_result_roundtrip_and_failed_guard(monkeypatch):
    """PG backend stores/replays results and never overwrites a done row with failed."""
    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")
    rows: dict[tuple[str, str], dict[str, Any]] = {}

    def fake_upsert(table, row, on_conflict, **_kwargs):
        assert table == "analysis_results"
        assert on_conflict == "attempt_id,kind"
        rows[(row["attempt_id"], row["kind"])] = dict(row)

    def fake_select(table, params=None, single=False):
        assert table == "analysis_results"
        aid = str((params or {}).get("attempt_id", "")).replace("eq.", "")
        kind = str((params or {}).get("kind", "")).replace("eq.", "")
        uid = str((params or {}).get("user_id", "")).replace("eq.", "")
        row = rows.get((aid, kind))
        if not row or (uid and row.get("user_id") != uid):
            return None
        return {
            k: row.get(k)
            for k in ("status", "result_json", "error_code", "error_msg", "updated_at")
        }

    def fake_update(table, values, filters, **_kwargs):
        assert table == "analysis_results"
        aid = str(filters["attempt_id"]).replace("eq.", "")
        kind = str(filters["kind"]).replace("eq.", "")
        uid = str(filters.get("user_id", "")).replace("eq.", "")
        row = rows.get((aid, kind))
        if row is None or (uid and row.get("user_id") != uid):
            return
        if filters.get("status") == "neq.done" and row.get("status") == "done":
            return
        row.update(values)

    monkeypatch.setattr(pg_client, "upsert", fake_upsert)
    monkeypatch.setattr(pg_client, "select", fake_select)
    monkeypatch.setattr(pg_client, "update", fake_update)
    deleted: list[dict[str, Any]] = []
    monkeypatch.setattr(
        pg_client,
        "delete",
        lambda table, filters, **_kwargs: deleted.append({"table": table, "filters": filters}),
    )

    db.mark_analysis_result_running("attempt-pg", "practice", "u1")
    running = db.get_analysis_result("attempt-pg", "practice", "u1")
    assert running["status"] == "running"
    assert running["result"] is None

    db.save_analysis_result("attempt-pg", "practice", "u1", {"ok": True, "score": 88})
    done = db.get_analysis_result("attempt-pg", "practice", "u1")
    assert done["status"] == "done"
    assert done["result"] == {"ok": True, "score": 88}
    assert any(
        d["table"] == "analysis_results"
        and str((d["filters"] or {}).get("updated_at", "")).startswith("lt.")
        for d in deleted
    )

    # Failed update must not clobber a completed result.
    db.mark_analysis_result_failed("attempt-pg", "practice", "u1", "X", "boom")
    still_done = db.get_analysis_result("attempt-pg", "practice", "u1")
    assert still_done["status"] == "done"
    assert still_done["result"] == {"ok": True, "score": 88}

    # Wrong owner sees nothing.
    assert db.get_analysis_result("attempt-pg", "practice", "u2") is None


# =========================================================================
# 4. Clip storage abstraction (local vs EdgeOne Blob bridge)
# =========================================================================


def test_storage_blob_bridge_roundtrip(monkeypatch):
    monkeypatch.setenv("ITALK_CLIP_STORAGE", "blob")
    monkeypatch.setenv("ITALK_PUBLIC_ORIGIN", "https://italk.junnianzheng.cc")
    monkeypatch.setenv("ITALK_BLOB_BRIDGE_SECRET", "bridge-secret-xyz")

    store: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-internal-blob-secret") == "bridge-secret-xyz"
        key = request.url.params.get("key") or ""
        if request.method == "PUT":
            store[key] = request.content
            return httpx.Response(200, json={"ok": True, "key": key})
        if request.method == "GET":
            if key not in store:
                return httpx.Response(404)
            return httpx.Response(200, content=store[key], headers={"Content-Type": "audio/wav"})
        if request.method == "DELETE":
            store.pop(key, None)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(405)

    orig_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: orig_client(transport=httpx.MockTransport(handler), **kw),
    )

    payload = b"RIFF" + b"\x00" * 40
    url = storage.save_clip("hi_test.wav", payload)
    assert url == "/api/clips/hi_test.wav"
    assert storage.read_clip_bytes("hi_test.wav") == payload
    storage.delete_clip("hi_test.wav")
    assert storage.read_clip_bytes("hi_test.wav") is None


# =========================================================================
# 5. Production ADMIN_JZ bootstrap guards
# =========================================================================


def test_production_admin_jz_bootstrap_requires_opt_in_and_strong_token(monkeypatch):
    monkeypatch.setenv("ITALK_ENV", "production")
    monkeypatch.setenv("ITALK_LOCAL_ADMIN_BOOTSTRAP", "1")
    monkeypatch.setenv("ITALK_ADMIN_JZ_BOOTSTRAP", "0")
    monkeypatch.setenv("ADMIN_TOKEN", "strong-random-token-1234567890")
    assert auth._local_admin_bootstrap_enabled() is False

    # Opt-in enabled but weak / placeholder token -> still disabled
    monkeypatch.setenv("ITALK_ADMIN_JZ_BOOTSTRAP", "1")
    monkeypatch.setenv("ADMIN_TOKEN", "short")
    assert auth._local_admin_bootstrap_enabled() is False
    monkeypatch.setenv("ADMIN_TOKEN", "change-me-to-a-long-random-admin-token")
    assert auth._local_admin_bootstrap_enabled() is False

    # Opt-in + strong non-placeholder token -> enabled while test mode & dev echo stay blocked
    monkeypatch.setenv("ADMIN_TOKEN", "prod_9f8e7d6c5b4a3210_random")
    monkeypatch.setenv("ITALK_ALLOW_TEST_MODE", "1")
    monkeypatch.setenv("ITALK_DEV_ECHO_OTP", "1")
    assert auth._local_admin_bootstrap_enabled() is True
    assert mailer.dev_echo_enabled() is False
    assert auth.cookie_secure() is True


# =========================================================================
# 6. Phase 0 diagnostic endpoint
# =========================================================================


def test_admin_diagnostics_requires_valid_admin_token(isolated_db, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "diag-secret-token-12345678")
    monkeypatch.setenv("ITALK_DB_BACKEND", "sqlite")
    monkeypatch.setenv("ITALK_CLIP_STORAGE", "local")

    orig_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: orig_client(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True})),
            **kw,
        ),
    )

    with TestClient(app) as client:
        no_hdr = client.post("/api/admin/diagnostics")
        assert no_hdr.status_code == 403
        assert no_hdr.json()["code"] == "ADMIN_REQUIRED"

        bad_hdr = client.post("/api/admin/diagnostics", headers={"X-Admin-Token": "wrong"})
        assert bad_hdr.status_code == 403

        ok = client.post("/api/admin/diagnostics", headers={"X-Admin-Token": "diag-secret-token-12345678"})
        assert ok.status_code == 200, ok.text
        data = ok.json()
        assert data["ok"] is True
        assert data["runtime"]["db_backend"] == "sqlite"
        assert data["runtime"]["clip_storage"] == "local"
        assert "diag-secret-token-12345678" not in json.dumps(data)


# =========================================================================
# 7. EdgeOne Python Cloud Function ASGI entry wrapper
# =========================================================================


def test_edgeone_python_entry_normalizes_stripped_and_unstripped_api_paths(isolated_db, monkeypatch):
    import asyncio
    import importlib.util
    from pathlib import Path

    entry_path = Path(__file__).resolve().parents[2] / "cloud-functions" / "api" / "[[default]].py"
    bundle_data_path = entry_path.with_name("_italk_bundle_data.py")
    assert bundle_data_path.is_file(), "Run node scripts/build_edgeone.mjs first"
    bundle_text = bundle_data_path.read_text(encoding="utf-8")
    for forbidden in ("FastAPI", "BaseHTTPRequestHandler", "Flask", "Django"):
        assert forbidden not in bundle_text, f"Forbidden route-scanner token {forbidden} in _italk_bundle_data.py"

    spec = importlib.util.spec_from_file_location("edgeone_api_entry", entry_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setenv("ADMIN_TOKEN", "entry-diag-token-12345678")
    monkeypatch.setenv("ITALK_DB_BACKEND", "sqlite")
    monkeypatch.setenv("ITALK_CLIP_STORAGE", "local")
    orig_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: orig_client(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True})),
            **kw,
        ),
    )

    with TestClient(mod.app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/health").status_code == 200
        probe = client.get("/api/_edgeone_probe")
        assert probe.status_code == 200 and probe.json()["import_ok"] is True
        probe2 = client.get("/_edgeone_probe")
        assert probe2.status_code == 200 and probe2.json()["ok"] is True
        boot = client.get("/api/bootstrap")
        assert boot.status_code == 401 and boot.json()["code"] == "AUTH_REQUIRED"
        assert client.post("/api/admin/diagnostics", headers={"X-Admin-Token": "entry-diag-token-12345678"}).status_code == 200
        assert client.post("/admin/diagnostics", headers={"X-Admin-Token": "entry-diag-token-12345678"}).status_code == 200

    # Verify all raw ASGI (path, root_path) combinations including EdgeOne's
    # path="/api/..." + root_path="/api" case.
    async def _raw_call(path: str, root_path: str) -> int:
        sent: list[dict[str, Any]] = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": path,
            "raw_path": path.encode("latin-1"),
            "root_path": root_path,
            "query_string": b"",
            "headers": [],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            sent.append(msg)

        await mod.app(scope, receive, send)
        return next(m["status"] for m in sent if m["type"] == "http.response.start")

    for p, rp in (
        ("/api/health", ""),
        ("/health", ""),
        ("/api/health", "/api"),
        ("/health", "/api"),
        ("/api/api/health", "/api"),
        ("/api/_edgeone_probe", "/api"),
        ("/_edgeone_probe", "/api"),
    ):
        assert asyncio.run(_raw_call(p, rp)) == 200, (p, rp)


# =========================================================================
# 8. Admin ASR engine switch (qwen-omni <-> stepaudio-2.5-asr)
# =========================================================================


def test_admin_asr_switch_and_stepfun_json_format(isolated_db, monkeypatch, tmp_path):
    import asyncio
    import dataclasses
    import wave

    from app import ai_clients, db, errors

    db.invalidate_asr_engine_cache()

    # Without ASR_API_KEY, switching to stepfun must fail cleanly with 400 ASR_KEY_MISSING
    monkeypatch.setattr(ai_clients.ms, "asr", dataclasses.replace(ai_clients.ms.asr, api_key=""))
    with pytest.raises(errors.ApiError) as exc_info:
        auth.admin_update_settings(asr_engine="stepfun")
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "ASR_KEY_MISSING"

    # Switching to omni works even without ASR_API_KEY
    res_omni = auth.admin_update_settings(asr_engine="omni")
    assert res_omni["asr"]["selected_engine"] == "omni"

    # With ASR_API_KEY present, switching to stepfun persists and uses response_format="json"
    monkeypatch.setattr(ai_clients.ms, "asr", dataclasses.replace(ai_clients.ms.asr, api_key="test-step-key"))
    monkeypatch.setattr(ai_clients.ms, "omni", dataclasses.replace(ai_clients.ms.omni, api_key="test-omni-key"))
    monkeypatch.setenv("ITALK_OMNI_VOCAL_DIAG", "0")

    res_sf = auth.admin_update_settings(asr_engine="stepfun")
    assert res_sf["asr"]["selected_engine"] == "stepfun"
    assert ai_clients.resolve_asr_engine() == "stepfun"

    wav_path = tmp_path / "tiny.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 16000)

    seen: list[tuple[str, str]] = []

    class _FakeAsyncClient:
        async def post(
            self, url, headers=None, data=None, files=None, json=None, content=None, timeout=None, extensions=None
        ):
            del headers, files, json, content, timeout, extensions
            req = httpx.Request("POST", url)
            if "/audio/transcriptions" in url:
                seen.append(("stepfun", str((data or {}).get("response_format"))))
                return httpx.Response(200, json={"text": "测试录音，嗯，你好。"}, request=req)
            seen.append(("omni", "unexpected"))
            return httpx.Response(500, json={"error": "should not call omni"}, request=req)

    monkeypatch.setattr(ai_clients, "_get_async_client", lambda: _FakeAsyncClient())

    out = asyncio.run(ai_clients.transcribe_and_listen(wav_path, need_vocal_diag=True))
    assert out["engine"] == "stepaudio-2.5-asr"
    assert out["transcript"] == "测试录音，嗯，你好。"
    assert out["asr_meta"]["used_dedicated_asr"] is True
    assert seen == [("stepfun", "json")]


def test_stepfun_long_audio_skip_full_omni_and_short_audio_keeps_fallback(
    isolated_db, monkeypatch, tmp_path
):
    """StepFun failure behavior is duration-aware.

    - Long practice audio (> ITALK_OMNI_FULL_FALLBACK_MAX_S): skip the full-file
      OMNI base64 upload (the same large payload that just stalled) and let the
      evaluator's pause-aligned chunked OMNI retry recover it.
    - Short audio: keep the existing whole-file OMNI fallback with vocal diag.
    """
    import asyncio
    import dataclasses
    import json
    import wave

    from app import ai_clients

    monkeypatch.setattr(ai_clients.ms, "asr", dataclasses.replace(ai_clients.ms.asr, api_key="sf-key"))
    monkeypatch.setattr(ai_clients.ms, "omni", dataclasses.replace(ai_clients.ms.omni, api_key="omni-key"))
    monkeypatch.setattr(ai_clients, "resolve_asr_engine", lambda: "stepfun")
    monkeypatch.setenv("ITALK_OMNI_VOCAL_DIAG", "0")
    monkeypatch.setenv("ITALK_STEPFUN_TOTAL_TIMEOUT_S", "30")
    monkeypatch.setenv("ITALK_OMNI_FULL_FALLBACK_MAX_S", "34")

    wav_path = tmp_path / "audio.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 16000)

    real_audio_meta = ai_clients._audio_meta
    duration_box = {"value": 50.2}

    def fake_audio_meta(path):
        meta = real_audio_meta(path)
        meta["duration_s"] = duration_box["value"]
        return meta

    monkeypatch.setattr(ai_clients, "_audio_meta", fake_audio_meta)

    calls: list[str] = []

    class _FakeAsyncClient:
        async def post(self, url, **kwargs):
            del kwargs
            calls.append(str(url))
            req = httpx.Request("POST", url)
            if "/audio/transcriptions" in url:
                raise httpx.ReadTimeout("timed out", request=req)
            raise AssertionError("full OMNI upload must be skipped for long practice audio")

    monkeypatch.setattr(ai_clients, "_get_async_client", lambda: _FakeAsyncClient())
    long_out = asyncio.run(
        ai_clients.transcribe_and_listen(
            wav_path, context_hint="M09 practice", need_vocal_diag=True
        )
    )
    assert len(calls) == 1 and "/audio/transcriptions" in calls[0]
    assert long_out["transcript"] == ""
    assert long_out["engine"] == "fallback"
    meta = long_out["asr_meta"]
    assert meta["used_dedicated_asr"] is False
    assert meta["stepfun_failed"] is True
    assert meta["skip_full_omni"] is True
    assert "ReadTimeout" in meta["diag_line"]
    assert "直接分片OMNI" in meta["diag_line"]
    assert "tcp" in meta["diag_line"] and "up" in meta["diag_line"] and "rd" in meta["diag_line"]
    assert "stepfun_net" in meta

    # Short audio keeps the legacy whole-file OMNI fallback.
    duration_box["value"] = 20.0
    calls.clear()
    omni_content = json.dumps(
        {
            "transcript": "测试转写，嗯，保留填充词。",
            "segments": ["测试转写，嗯，保留填充词。"],
            "vocal_diag": {"tone_energy_score": 79, "sincerity_note": "声音自然"},
        },
        ensure_ascii=False,
    )

    class _FakeFallbackClient:
        async def post(self, url, **kwargs):
            del kwargs
            calls.append(str(url))
            req = httpx.Request("POST", url)
            if "/audio/transcriptions" in url:
                raise httpx.ReadTimeout("timed out", request=req)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": omni_content}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 10},
                },
                request=req,
            )

    monkeypatch.setattr(ai_clients, "_get_async_client", lambda: _FakeFallbackClient())
    short_out = asyncio.run(
        ai_clients.transcribe_and_listen(
            wav_path, context_hint="M09 practice", need_vocal_diag=True
        )
    )
    assert any("/audio/transcriptions" in c for c in calls)
    assert any("/chat/completions" in c for c in calls)
    assert short_out["asr_meta"]["skip_full_omni"] is False
    assert "回退OMNI" in short_out["asr_meta"]["diag_line"]
    assert short_out["transcript"] == "测试转写，嗯，保留填充词。"
    assert short_out["vocal_diag"]["tone_energy_score"] == 79


def test_stepfun_total_timeout_caps_slow_attempt(isolated_db, monkeypatch, tmp_path):
    """A slow/hanging StepFun attempt is bounded by the overall budget, not phase timeouts."""
    import asyncio
    import dataclasses
    import time
    import wave

    from app import ai_clients

    monkeypatch.setattr(ai_clients.ms, "asr", dataclasses.replace(ai_clients.ms.asr, api_key="sf-key"))
    monkeypatch.setattr(ai_clients.ms, "omni", dataclasses.replace(ai_clients.ms.omni, api_key="omni-key"))
    monkeypatch.setattr(ai_clients, "resolve_asr_engine", lambda: "stepfun")
    monkeypatch.setenv("ITALK_STEPFUN_TOTAL_TIMEOUT_S", "0.05")
    monkeypatch.setenv("ITALK_OMNI_FULL_FALLBACK_MAX_S", "34")

    wav_path = tmp_path / "slow.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 16000)

    real_audio_meta = ai_clients._audio_meta

    def fake_audio_meta(path):
        meta = real_audio_meta(path)
        meta["duration_s"] = 50.2
        return meta

    monkeypatch.setattr(ai_clients, "_audio_meta", fake_audio_meta)

    class _SlowClient:
        async def post(self, url, **kwargs):
            del url, kwargs
            await asyncio.sleep(1.0)
            raise AssertionError("wait_for should cancel the slow StepFun call")

    monkeypatch.setattr(ai_clients, "_get_async_client", lambda: _SlowClient())
    started = time.perf_counter()
    out = asyncio.run(
        ai_clients.transcribe_and_listen(
            wav_path, context_hint="M09 practice", need_vocal_diag=True
        )
    )
    elapsed = time.perf_counter() - started
    assert elapsed < 0.5
    assert out["asr_meta"]["stepfun_failed"] is True
    assert out["asr_meta"]["skip_full_omni"] is True
    assert "Timeout" in out["asr_meta"]["stepfun_error"]
    assert "直接分片OMNI" in out["asr_meta"]["diag_line"]


def test_omni_chunk_total_timeout_and_net_diagnostics(isolated_db, monkeypatch, tmp_path):
    """Chunked OMNI calls have their own total budget and failure phase diagnostics."""
    import asyncio
    import dataclasses
    import time
    import wave

    from app import ai_clients

    monkeypatch.setattr(ai_clients.ms, "omni", dataclasses.replace(ai_clients.ms.omni, api_key="omni-key"))
    monkeypatch.setenv("ITALK_OMNI_CHUNK_TOTAL_TIMEOUT_S", "0.05")

    wav_path = tmp_path / "chunk.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 16000)

    captured: list[dict[str, Any]] = []

    class _SlowChunkClient:
        async def post(self, url, **kwargs):
            captured.append({"url": str(url), **kwargs})
            trace = (kwargs.get("extensions") or {}).get("trace")
            if trace:
                await trace("http.send_request_body.started", {})
            await asyncio.sleep(1.0)
            raise AssertionError("wait_for should cancel the slow chunk call")

    monkeypatch.setattr(ai_clients, "_get_async_client", lambda: _SlowChunkClient())
    started = time.perf_counter()
    out = asyncio.run(
        ai_clients.transcribe_chunk_omni(
            wav_path, context_hint="M09", chunk_index=1, chunk_total=2
        )
    )
    elapsed = time.perf_counter() - started
    assert elapsed < 0.5
    assert out["finish_reason"] == "error"
    assert out["transcript"] == ""
    assert "Timeout" in str(out["error_type"])
    assert "net" in out and out["net"]["upload_ms"] >= 20
    assert len(captured) == 1
    assert isinstance(captured[0]["content"], bytes)
    assert isinstance(captured[0]["timeout"], httpx.Timeout)


def test_mp3_omni_fallback_uses_mp3_format(monkeypatch, tmp_path, isolated_db):
    """Full-file OMNI fallback must send format='mp3' with an audio/mpeg data URI."""
    import asyncio
    import dataclasses
    import json

    from app import ai_clients

    monkeypatch.setattr(ai_clients.ms, "asr", dataclasses.replace(ai_clients.ms.asr, api_key="sf-key"))
    monkeypatch.setattr(ai_clients.ms, "omni", dataclasses.replace(ai_clients.ms.omni, api_key="omni-key"))
    monkeypatch.setattr(ai_clients, "resolve_asr_engine", lambda: "stepfun")
    monkeypatch.setenv("ITALK_OMNI_VOCAL_DIAG", "0")

    # 100 valid MPEG-2 Layer III 16kHz 32kbps mono CBR frames = 3.6s
    frame = bytes([0xFF, 0xF3, 0x48, 0xC4]) + (b"\x00" * 140)
    mp3_path = tmp_path / "sample.mp3"
    mp3_path.write_bytes(frame * 100)

    requests: list[dict[str, Any]] = []
    omni_content = json.dumps(
        {"transcript": "测试 MP3 转写。", "segments": ["测试 MP3 转写。"]},
        ensure_ascii=False,
    )

    class _FakeClient:
        async def post(self, url, **kwargs):
            req = httpx.Request("POST", url)
            if "/audio/transcriptions" in url:
                requests.append({"kind": "stepfun", "url": str(url)})
                raise httpx.ReadTimeout("timed out", request=req)
            requests.append({"kind": "omni", "url": str(url)})
            body = json.loads(kwargs["content"].decode("utf-8"))
            requests[-1]["audio"] = body["messages"][0]["content"][0]["input_audio"]
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": omni_content}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 5},
                },
                request=req,
            )

    monkeypatch.setattr(ai_clients, "_get_async_client", lambda: _FakeClient())
    out = asyncio.run(
        ai_clients.transcribe_and_listen(
            mp3_path, context_hint="M09", need_vocal_diag=True, duration_hint_s=3.6
        )
    )
    assert out["transcript"] == "测试 MP3 转写。"
    omni_req = next(r for r in requests if r["kind"] == "omni")
    assert omni_req["audio"]["format"] == "mp3"
    assert omni_req["audio"]["data"].startswith("data:audio/mpeg;base64,")


def test_long_stepfun_failure_forces_chunked_retry_even_with_low_speech(
    isolated_db, monkeypatch, tmp_path
):
    """P0 guard: skip_full_omni must never degrade into a full-file OMNI retry.

    - A 50s recording with <3s effective speech would normally pass the
      completeness gate with an empty transcript; StepFun failure must force
      the pause-aligned chunked rescue instead of silently returning empty.
    - If the duration source ever disagrees with split_wav_on_pauses and yields
      one chunk, the evaluator bisects at the real file midpoint and still calls
      chunked OMNI (never transcribe_chunk_omni on the full file).
    """
    import asyncio
    import wave

    from app import ai_clients, audio_dsp, db, evaluator

    wav_path = tmp_path / "long_50s.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * (16000 * 50))

    acoustics = {
        "duration_ms": 50000,
        "effective_speech_ms": 1000,
        "first_speech_latency_ms": 0,
        "speech_segments": [[0, 1000]],
        "silence_segments": [[1000, 50000]],
        "pause_gaps": [[1000, 50000]],
        "valid_pause_count": 0,
        "valid_pause_ratio": 0.0,
        "f0_median_hz": 0.0,
        "f0_iqr_hz": 0.0,
        "f0_first_15s_ratio": 1.0,
        "pitch_variation_level": "balanced",
        "rms_cv": 0.0,
    }

    async def fake_initial(*_args, **_kwargs):
        return {
            "engine": "fallback",
            "timestamp_source": "none",
            "transcript": "",
            "raw_segments": [],
            "vocal_diag": {},
            "asr_meta": {
                "used_dedicated_asr": False,
                "finish_reason": "",
                "stepfun_failed": True,
                "skip_full_omni": True,
                "diag_line": "SF失败(ReadTimeout 30000ms; net —)→直接分片OMNI",
            },
        }

    chunk_calls: list[int] = []

    async def fake_chunked(chunk_list, **_kwargs):
        chunk_calls.append(len(chunk_list))
        return [
            {
                "start_ms": ch["start_ms"],
                "end_ms": ch["end_ms"],
                "path": ch["path"],
                "transcript": "这是一段用于验证分片回退的转写内容。",
                "segments": [{"text": "这是一段用于验证分片回退的转写内容。"}],
                "finish_reason": "stop",
                "usage": {},
            }
            for ch in chunk_list
        ]

    async def fake_text(*, system_prompt, user_payload, max_tokens=2200):
        del system_prompt, max_tokens
        sents = user_payload["sentences"]
        return {
            "scores": {"fluency": 82, "structure": 84, "presence": 83, "vocal_energy": 80},
            "overall_summary": "结构清晰。",
            "pre_apology_alert": {"triggered": False, "sentence_id": None, "phrase": "", "feedback": ""},
            "structure_check": {
                "bluf_first_10s": True,
                "covered_parts": ["Past", "Present", "Future"],
                "missing_parts": [],
                "comment": "完整",
            },
            "special_mode_check": {"passed": True, "note": "通过"},
            "clips": {
                "highlight": {"sentence_ids": [sents[0]["id"]], "reason": "开场具体"},
                "improve": {
                    "sentence_ids": [sents[-1]["id"]],
                    "reason": "可更聚焦",
                    "issue": "铺垫略长",
                    "rewrite_demo": "先说结论。",
                },
            },
        }

    async def forbidden_full_chunk(*_args, **_kwargs):
        raise AssertionError("skip_full_omni must never call transcribe_chunk_omni on the full file")

    monkeypatch.setattr(ai_clients, "transcribe_and_listen", fake_initial)
    monkeypatch.setattr(ai_clients, "transcribe_wav_chunked_omni", fake_chunked)
    monkeypatch.setattr(ai_clients, "transcribe_chunk_omni", forbidden_full_chunk)
    monkeypatch.setattr(ai_clients, "chat_text_json", fake_text)
    # Force the duration-source mismatch: the pause splitter returns one chunk.
    monkeypatch.setattr(
        audio_dsp,
        "split_wav_on_pauses",
        lambda *a, **k: [{"path": wav_path, "start_ms": 0, "end_ms": 50000}],
    )

    res = asyncio.run(
        evaluator.evaluate_practice(
            wav_path=wav_path,
            practice_type="M09",
            payload={"code": "M09", "name": "先热爱后姓名", "title": "测试"},
            events={},
            user_id=db.TEST_SANDBOX_USER_ID,
            precomputed_acoustics=acoustics,
        )
    )
    assert chunk_calls == [2]
    meta = res["rule_diagnostics"]["asr_meta"]
    assert meta["retry_mode"] == "chunked_omni"
    assert meta["chunks_count"] == 2
    assert meta["retry_accepted"] is True
    assert "stepfun_failed_empty_transcript" in meta["initial_check"]["reasons"]
    assert res["acoustic_summary"]["asr_engine"] == "fallback + retry:chunked_omni"


def test_phase_timer_finalize_open_records_inflight_span():
    """Failure diagnostics must include spans that never emitted a .complete event."""
    import asyncio

    from app import ai_clients

    timer = ai_clients._PhaseTimer(1024)

    async def scenario():
        await timer.trace("http.send_request_body.started", {})
        await asyncio.sleep(0.03)
        timer.finalize_open()
        return timer.summary(30)

    summary = asyncio.run(scenario())
    assert summary["upload_ms"] >= 20
    assert summary["total_ms"] == 30


# =========================================================================
# 9. Pure-Python CBR MP3 frame parser, slicer & MP3 routing
# =========================================================================


def test_mp3_frame_parser_and_slicer(tmp_path):
    from app import ai_clients, audio_dsp

    # Construct 100 valid MPEG-2 Layer III 16kHz 32kbps mono CBR frames (144 bytes / 36ms each)
    # Header bytes: 0xFF 0xF3 0x48 0xC4 -> sync=11111111111, MPEG-2(10), LayerIII(01), no CRC(1),
    # bitrate_idx=4(32kbps), sr_idx=2(16000Hz), pad=0, mono(11).
    frame = bytes([0xFF, 0xF3, 0x48, 0xC4]) + (b"\x00" * 140)
    mp3_path = tmp_path / "sample.mp3"
    mp3_path.write_bytes(frame * 100)

    assert audio_dsp.detect_audio_format(mp3_path) == "mp3"
    frames = audio_dsp.parse_mp3_frames(mp3_path.read_bytes())
    assert len(frames) == 100
    assert audio_dsp.get_audio_duration_ms(mp3_path) == 3600

    out_path = tmp_path / "slice.mp3"
    audio_dsp.slice_audio_clip(mp3_path, 720, 1800, out_path)
    assert out_path.exists()
    slice_ms = audio_dsp.get_audio_duration_ms(out_path)
    assert 1000 <= slice_ms <= 1200

    am = ai_clients._audio_meta(mp3_path)
    assert am["format"] == "mp3"
    assert am["mime"] == "audio/mpeg"
    assert am["duration_s"] == 3.6


# =========================================================================
# 10. /api/clips delivery: byte-range 206 for <audio> + EdgeOne Node route
# =========================================================================


def _save_clip_session(user_id: str, clip_url: str, *, improve_url: str | None = None) -> None:
    db.save_practice_session(
        practice_type="M09",
        prompt_payload={"title": "clip delivery test"},
        transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 3000, "text": "测试切片"}],
        acoustic_summary={"duration_s": 3.0},
        ai_feedback={
            "scores": {"fluency": 82, "structure": 84, "presence": 86, "vocal_energy": 80},
            "pre_apology_alert": {"triggered": False},
        },
        highlight_clip_url=clip_url,
        improve_clip_url=improve_url,
        user_id=user_id,
    )


def test_clip_delivery_range_mp3_and_wav_local(isolated_db):
    """Local FileResponse path must honour Range for MP3 and WAV clips."""
    from pathlib import Path

    from tests.qa_helpers import login_cookie

    user_id = "qa-clip-range"
    mp3_name = "hi_range_test.mp3"
    wav_name = "imp_range_test.wav"
    mp3_bytes = bytes([0xFF, 0xF3, 0x48, 0xC4]) + bytes(range(256)) * 4
    wav_bytes = b"RIFF" + b"\x00" * 1020
    (Path(db.CLIPS_DIR) / mp3_name).write_bytes(mp3_bytes)
    (Path(db.CLIPS_DIR) / wav_name).write_bytes(wav_bytes)
    _save_clip_session(
        user_id,
        f"/api/clips/{mp3_name}",
        improve_url=f"/api/clips/{wav_name}",
    )

    with TestClient(app) as client:
        login_cookie(client, user_id, email=f"{user_id}@example.com")

        full = client.get(f"/api/clips/{mp3_name}")
        assert full.status_code == 200, full.text
        assert full.headers["content-type"].startswith("audio/mpeg")
        assert full.headers.get("accept-ranges") == "bytes"
        assert full.content == mp3_bytes

        first = client.get(f"/api/clips/{mp3_name}", headers={"Range": "bytes=0-1"})
        assert first.status_code == 206, first.text
        assert first.headers["content-range"] == f"bytes 0-1/{len(mp3_bytes)}"
        assert first.headers["content-type"].startswith("audio/mpeg")
        assert first.content == mp3_bytes[:2]

        tail = client.get(f"/api/clips/{mp3_name}", headers={"Range": "bytes=-100"})
        assert tail.status_code == 206, tail.text
        assert tail.headers["content-range"] == f"bytes {len(mp3_bytes) - 100}-{len(mp3_bytes) - 1}/{len(mp3_bytes)}"
        assert tail.content == mp3_bytes[-100:]

        open_ended = client.get(f"/api/clips/{mp3_name}", headers={"Range": "bytes=100-"})
        assert open_ended.status_code == 206, open_ended.text
        assert open_ended.content == mp3_bytes[100:]

        unsatisfiable = client.get(
            f"/api/clips/{mp3_name}", headers={"Range": f"bytes={len(mp3_bytes)}-"}
        )
        assert unsatisfiable.status_code == 416
        assert unsatisfiable.headers["content-range"] == f"bytes */{len(mp3_bytes)}"

        wav_part = client.get(f"/api/clips/{wav_name}", headers={"Range": "bytes=0-3"})
        assert wav_part.status_code == 206, wav_part.text
        assert wav_part.headers["content-type"].startswith("audio/wav")
        assert wav_part.content == wav_bytes[:4]


def test_clip_delivery_range_blob_fallback(isolated_db, monkeypatch):
    """Python Blob fallback path (used if the Node clip function is bypassed)."""
    from tests.qa_helpers import login_cookie

    user_id = "qa-clip-blob"
    clip_name = "hi_blob_test.mp3"
    payload = bytes(range(256)) * 3 + b"tail"
    _save_clip_session(user_id, f"/api/clips/{clip_name}")

    monkeypatch.setattr(storage, "is_blob_storage", lambda: True)
    monkeypatch.setattr(
        storage,
        "read_clip_bytes",
        lambda name: payload if name == clip_name else None,
    )

    with TestClient(app) as client:
        login_cookie(client, user_id, email=f"{user_id}@example.com")

        full = client.get(f"/api/clips/{clip_name}")
        assert full.status_code == 200, full.text
        assert full.headers["content-type"].startswith("audio/mpeg")
        assert full.headers["accept-ranges"] == "bytes"
        assert full.content == payload

        part = client.get(f"/api/clips/{clip_name}", headers={"Range": "bytes=10-19"})
        assert part.status_code == 206, part.text
        assert part.headers["content-range"] == f"bytes 10-19/{len(payload)}"
        assert part.content == payload[10:20]

        suffix = client.get(f"/api/clips/{clip_name}", headers={"Range": "bytes=-16"})
        assert suffix.status_code == 206, suffix.text
        assert suffix.content == payload[-16:]

        unsatisfiable = client.get(f"/api/clips/{clip_name}", headers={"Range": "bytes=9999-"})
        assert unsatisfiable.status_code == 416
        assert unsatisfiable.headers["content-range"] == f"bytes */{len(payload)}"

        # Malformed / multi-range requests fall back to a full 200 response.
        malformed = client.get(f"/api/clips/{clip_name}", headers={"Range": "bytes=abc"})
        assert malformed.status_code == 200
        assert malformed.content == payload
        multi = client.get(f"/api/clips/{clip_name}", headers={"Range": "bytes=0-1,4-5"})
        assert multi.status_code == 200
        assert multi.content == payload


def test_edgeone_clip_handler_avoids_unsupported_pg_or_and_supports_range():
    """Guard the exact root cause: @edgeone/makers-pg has no .or() builder."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    handler = (
        root / "cloud-functions" / "api" / "clips" / "[filename].js"
    ).read_text(encoding="utf-8")
    code_only = re.sub(r"/\*.*?\*/", "", handler, flags=re.S)
    code_only = re.sub(r"^\s*//.*$", "", code_only, flags=re.M)
    assert ".or(" not in code_only
    assert '.in(column, urls)' in handler
    assert 'consistency: "strong"' in handler
    assert "Content-Range" in handler and "status: 206" in handler and "status: 416" in handler
    assert "highlight_clip_url" in handler and "improve_clip_url" in handler

    bridge = (root / "cloud-functions" / "_internal" / "blob.js").read_text(encoding="utf-8")
    assert 'consistency: "strong"' in bridge

    pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
    assert pkg["dependencies"]["@edgeone/makers-pg"] == "0.0.2"
    assert pkg["dependencies"]["@edgeone/pages-blob"] == "0.0.21"
    assert pkg["scripts"]["test:clip"] == "node scripts/test_clip_handler.mjs"


def test_edgeone_clip_handler_contract_harness():
    """Run scripts/test_clip_handler.mjs (zero-dependency Node contract test)."""
    import shutil
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "test_clip_handler.mjs"
    assert script.is_file(), "scripts/test_clip_handler.mjs is missing"
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required to run the EdgeOne clip handler contract harness")
    proc = subprocess.run(
        [node, str(script)],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"


def test_pg_get_bootstrap_data_skips_redundant_upsert_and_count(monkeypatch):
    """PG bootstrap batches independent reads, skips upsert when profile exists, and avoids COUNT()."""
    from datetime import date

    from app import pg_db

    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")

    today = date(2026, 12, 28)
    today_str = today.isoformat()
    calls: list[tuple[str, str]] = []
    upsert_calls: list[str] = []
    count_calls: list[str] = []

    def fake_select(table, params=None, single=False):
        calls.append((table, str((params or {}).get("task_type") or "")))
        if table == "profiles":
            return {
                "id": "u1",
                "nickname": "即席练习者",
                "current_streak": 3,
                "longest_streak": 5,
                "streak_freeze_left": 1,
                "xp_agility": 20,
                "xp_structure": 20,
                "xp_composure": 20,
                "amethysts": 8,
                "energy": 5,
                "energy_reset_date": today_str,
                "ability_reward_level": 1,
                "practice_language": "zh",
            }
        if table == "daily_combo_overrides":
            return {
                "user_id": "u1",
                "combo_date": today_str,
                "reroll_count": 1,
                "combo_json": json.dumps({"warmup": {"code": "M01"}, "practice": {"code": "M07"}}),
            }
        if table == "user_achievements":
            return [{"achievement_key": "first_loop", "unlocked_at": f"{today_str}T01:00:00"}]
        if table == "practice_sessions":
            return [
                {
                    "session_date": today_str,
                    "warmup_type": "M01",
                    "warmup_metrics": "{}",
                    "practice_type": "M07",
                    "acoustic_summary": json.dumps({"filler_words_count": 0, "duration_s": 12}),
                    "ai_feedback": json.dumps({"scores": {"fluency": 88, "structure": 86, "presence": 85, "vocal_energy": 87}}),
                    "reflection_good": "清晰",
                    "reflection_next_focus": "停顿",
                }
            ]
        if table == "analysis_timings":
            return [{"audio_duration_s": 15.0, "total_ms": 4000}]
        return None

    def fake_upsert(table, *args, **kwargs):
        upsert_calls.append(table)

    def fake_count(table, *args, **kwargs):
        count_calls.append(table)
        return 1

    monkeypatch.setattr(pg_client, "select", fake_select)
    monkeypatch.setattr(pg_client, "upsert", fake_upsert)
    monkeypatch.setattr(pg_client, "count", fake_count)
    monkeypatch.setattr(pg_client, "update", lambda *args, **kwargs: None)

    data = pg_db.get_bootstrap_data("u1", active_engine="qwen-omni", today=today)
    assert upsert_calls == []
    assert count_calls == []
    assert data["profile"]["completed_today"] is True
    assert data["override"]["reroll_count"] == 1
    assert any(a["key"] == "first_loop" and a["unlocked"] for a in data["achievements"])
    assert data["latency_model"]["warmup"]["sample_count"] == 1
    assert data["latency_model"]["practice"]["sample_count"] == 1
    assert sorted(t for t, _ in calls) == [
        "analysis_timings",
        "analysis_timings",
        "daily_combo_overrides",
        "practice_sessions",
        "profiles",
        "user_achievements",
    ]


def test_pg_get_bootstrap_data_creates_missing_profile(monkeypatch):
    """When a profile row is missing, PG bootstrap falls back to _ensure_profile_pg once."""
    from datetime import date

    from app import pg_db

    monkeypatch.setenv("ITALK_DB_BACKEND", "pg")
    monkeypatch.setenv("ITALK_PG_URL", "https://demo.pg.edgeone.site")
    monkeypatch.setenv("ITALK_PG_SECRET_KEY", "sk_x")

    today = date(2026, 12, 28)
    today_str = today.isoformat()
    state = {"created": False, "upserts": 0}

    def fake_upsert(table, row, **_kwargs):
        if table == "profiles":
            state["created"] = True
            state["upserts"] += 1

    def fake_select(table, params=None, single=False):
        if table == "profiles":
            if not state["created"]:
                return None
            return {
                "id": "new-u",
                "nickname": "即席练习者",
                "current_streak": 0,
                "longest_streak": 0,
                "streak_freeze_left": 1,
                "xp_agility": 0,
                "xp_structure": 0,
                "xp_composure": 0,
                "amethysts": 5,
                "energy": 5,
                "energy_reset_date": today_str,
                "ability_reward_level": 1,
                "practice_language": "zh",
            }
        return [] if not single else None

    monkeypatch.setattr(pg_client, "select", fake_select)
    monkeypatch.setattr(pg_client, "upsert", fake_upsert)
    monkeypatch.setattr(pg_client, "update", lambda *args, **kwargs: None)

    data = pg_db.get_bootstrap_data("new-u", active_engine="qwen-omni", today=today)
    assert state["upserts"] == 1
    assert data["profile"]["completed_today"] is False
    assert data["override"] is None
    assert len(data["achievements"]) == len(db.ACHIEVEMENT_CATALOG)
