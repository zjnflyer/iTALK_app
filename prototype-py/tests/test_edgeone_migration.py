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
