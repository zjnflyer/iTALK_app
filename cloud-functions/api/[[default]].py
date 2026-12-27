"""EdgeOne Makers Python 3.10 ASGI Cloud Function catch-all entry point.

Serves every ``/api/*`` route via the existing FastAPI application in
``prototype-py/app/main.py``. Note that ``cloud-functions/api/clips/[filename].js``
takes precedence for authenticated Blob audio clip delivery.

EdgeOne's static framework detector expects an explicit ``FastAPI()`` instance
assigned to ``app`` directly in this module, so we declare ``app = FastAPI(...)``
here and mount the real iTALK ASGI app beneath a path normalizer that handles
both stripped (``/health``) and unstripped (``/api/health``) routing modes.
"""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI

_THIS_FILE = Path(__file__).resolve()
_REPO_ROOT = _THIS_FILE.parents[2] if len(_THIS_FILE.parents) > 2 else _THIS_FILE.parent
_PROTOTYPE_DIR = _REPO_ROOT / "prototype-py"
_BUNDLE_ZIP = _THIS_FILE.with_name("_italk_bundle.zip")

for _candidate in (_PROTOTYPE_DIR, _REPO_ROOT):
    if _candidate.exists() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

if _BUNDLE_ZIP.is_file() and str(_BUNDLE_ZIP) not in sys.path:
    sys.path.append(str(_BUNDLE_ZIP))

from app.main import app as _italk_app  # noqa: E402


class _ApiPrefixNormalizer:
    """Ensure inner FastAPI app always sees ``/api/...`` paths."""

    def __init__(self, inner_app: Any) -> None:
        self._inner = inner_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket"):
            path = str(scope.get("path") or "/")
            if not path.startswith("/"):
                path = "/" + path
            if not (path == "/api" or path.startswith("/api/")):
                new_path = "/api" if path == "/" else f"/api{path}"
                scope = dict(scope)
                scope["path"] = new_path
                if "raw_path" in scope:
                    scope["raw_path"] = new_path.encode("latin-1", errors="ignore")
                scope["root_path"] = ""
        await self._inner(scope, receive, send)


@asynccontextmanager
async def _lifespan(_outer: FastAPI):
    async with _italk_app.router.lifespan_context(_italk_app):
        yield


app = FastAPI(
    title="即席 iTALK · EdgeOne Cloud Functions",
    lifespan=_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.mount("/", _ApiPrefixNormalizer(_italk_app))
