"""Audio clip storage abstraction (local disk vs EdgeOne Pages Blob bridge).

In Stage 1 local mode, adaptive ``.wav`` slices are saved under
``prototype-py/data/clips/``. On EdgeOne Makers, Python Cloud Functions do
not have a native Blob SDK, so slices are written to an internal Node Cloud
Function (``/_internal/blob``) backed by ``@edgeone/pages-blob`` and served
publicly by ``cloud-functions/api/clips/[filename].js`` after session +
ownership verification.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx

from . import db

BLOB_BRIDGE_SECRET_HEADER = "X-Internal-Blob-Secret"
_BLOB_CLIENT: httpx.Client | None = None


def _get_blob_client() -> httpx.Client:
    global _BLOB_CLIENT
    if _BLOB_CLIENT is None or _BLOB_CLIENT.is_closed:
        _BLOB_CLIENT = httpx.Client(
            timeout=15.0,
            limits=httpx.Limits(max_keepalive_connections=6, max_connections=12),
        )
    return _BLOB_CLIENT


def is_blob_storage() -> bool:
    mode = os.getenv("ITALK_CLIP_STORAGE", "").strip().lower()
    if mode == "local":
        return False
    if mode == "blob":
        return True
    return os.getenv("ITALK_ENV", "").strip().lower() == "production"


def _bridge_base() -> str:
    return (
        os.getenv("ITALK_BLOB_BRIDGE_URL")
        or os.getenv("ITALK_PUBLIC_ORIGIN")
        or ""
    ).strip().rstrip("/")


def _bridge_secret() -> str:
    return os.getenv("ITALK_BLOB_BRIDGE_SECRET", "").strip()


def _safe_key(filename: str) -> str:
    safe = Path(filename).name
    if not safe or safe != filename:
        raise ValueError(f"Invalid clip filename: {filename!r}")
    return safe


def _clip_mime(key: str) -> str:
    return "audio/mpeg" if key.lower().endswith(".mp3") else "audio/wav"


def save_clip(filename: str, audio_bytes: bytes) -> str:
    """Persist a WAV/MP3 clip and return its authenticated API URL."""
    key = _safe_key(filename)
    if not is_blob_storage():
        db.ensure_dirs()
        (db.CLIPS_DIR / key).write_bytes(audio_bytes)
        return f"/api/clips/{key}"

    base = _bridge_base()
    secret = _bridge_secret()
    if not base or not secret:
        raise RuntimeError("Blob storage bridge is not configured (ITALK_PUBLIC_ORIGIN / ITALK_BLOB_BRIDGE_SECRET)")
    resp = _get_blob_client().put(
        f"{base}/_internal/blob",
        params={"key": key},
        content=audio_bytes,
        headers={
            BLOB_BRIDGE_SECRET_HEADER: secret,
            "Content-Type": _clip_mime(key),
        },
        timeout=15.0,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Blob bridge PUT failed (HTTP {resp.status_code}): {resp.text[:160]}")
    return f"/api/clips/{key}"


def read_clip_bytes(filename: str) -> bytes | None:
    """Read raw WAV/MP3 clip bytes from local disk or Blob bridge (fallback path)."""
    key = _safe_key(filename)
    if not is_blob_storage():
        clip_path = db.CLIPS_DIR / key
        if not clip_path.is_file():
            return None
        return clip_path.read_bytes()

    base = _bridge_base()
    secret = _bridge_secret()
    if not base or not secret:
        return None
    resp = _get_blob_client().get(
        f"{base}/_internal/blob",
        params={"key": key},
        headers={BLOB_BRIDGE_SECRET_HEADER: secret},
        timeout=15.0,
    )
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        raise RuntimeError(f"Blob bridge GET failed (HTTP {resp.status_code}): {resp.text[:160]}")
    return resp.content


def delete_clip(filename: str) -> None:
    """Best-effort deletion of a clip from local disk or Blob bridge."""
    try:
        key = _safe_key(filename)
    except ValueError:
        return
    if not is_blob_storage():
        clip_path = db.CLIPS_DIR / key
        if clip_path.is_file():
            try:
                clip_path.unlink()
            except OSError:
                pass
        return

    base = _bridge_base()
    secret = _bridge_secret()
    if not base or not secret:
        return
    try:
        _get_blob_client().delete(
            f"{base}/_internal/blob",
            params={"key": key},
            headers={BLOB_BRIDGE_SECRET_HEADER: secret},
            timeout=10.0,
        )
    except Exception:
        pass
