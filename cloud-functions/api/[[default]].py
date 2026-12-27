"""EdgeOne Makers Python 3.10 ASGI Cloud Function catch-all entry point.

Serves every ``/api/*`` route directly on a flat ``FastAPI()`` instance (avoiding
``app.mount("/")`` sub-app indirection).

Backend loading priority:
1. Full repository checkout (``prototype-py/`` + repo root).
2. Embedded DEFLATE ZIP data module (``_italk_bundle_data.py``) decoded into
   ``/tmp/_italk_bundle.zip`` and loaded via Python's built-in ``zipimport``.

If backend loading ever fails inside EdgeOne's container, this module stays
alive and returns safe, secret-free diagnostic JSON instead of an opaque 404.
"""

from __future__ import annotations

import base64
import importlib.util
import os
import sys
import tempfile
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

_THIS_FILE = Path(__file__).resolve()
_THIS_DIR = _THIS_FILE.parent
_LOADER_USED = "none"
_IMPORT_ERROR: str | None = None
_IMPORT_TRACEBACK: str | None = None

_italk_app: FastAPI | None = None
_api_error_handler: Any = None
_csrf_origin_guard: Any = None
_ApiError: Any = None


def _list_dir_safe(directory: Path) -> list[str]:
    try:
        return sorted(p.name for p in directory.iterdir())[:40]
    except Exception as exc:
        return [f"<err: {exc}>"]


def _load_bundle_into_sys_path() -> bool:
    bundle_py = _THIS_DIR / "_italk_bundle_data.py"
    if not bundle_py.is_file():
        return False
    spec = importlib.util.spec_from_file_location("_italk_bundle_data", bundle_py)
    if spec is None or spec.loader is None:
        return False
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    b64 = getattr(mod, "BUNDLE_ZIP_B64", "")
    if not b64:
        return False
    raw = base64.b64decode(b64)
    tmp_dir = Path(tempfile.gettempdir())
    target = tmp_dir / "_italk_bundle.zip"
    # Atomic replace avoids partial reads during concurrent cold starts.
    tmp_file = tmp_dir / f"_italk_bundle.{os.getpid()}.tmp"
    tmp_file.write_bytes(raw)
    os.replace(tmp_file, target)
    target_str = str(target)
    if target_str not in sys.path:
        sys.path.insert(0, target_str)
    return True


def _bootstrap_backend() -> None:
    global _LOADER_USED, _IMPORT_ERROR, _IMPORT_TRACEBACK
    global _italk_app, _api_error_handler, _csrf_origin_guard, _ApiError

    try:
        repo_root = _THIS_FILE.parents[2] if len(_THIS_FILE.parents) > 2 else None
        proto_dir = repo_root / "prototype-py" if repo_root is not None else None
        if (
            repo_root is not None
            and proto_dir is not None
            and (proto_dir / "app" / "main.py").is_file()
            and (repo_root / "model_selection.py").is_file()
        ):
            for candidate in (str(proto_dir), str(repo_root)):
                if candidate not in sys.path:
                    sys.path.insert(0, candidate)
            _LOADER_USED = "repo_checkout"
        elif _load_bundle_into_sys_path():
            _LOADER_USED = "embedded_bundle"
        else:
            raise RuntimeError(
                "Could not locate prototype-py/app/main.py or _italk_bundle_data.py"
            )

        from app.errors import ApiError as imported_api_error
        from app.main import (
            _api_error_handler as imported_error_handler,
            _csrf_origin_guard as imported_csrf_guard,
            app as imported_app,
        )

        _italk_app = imported_app
        _api_error_handler = imported_error_handler
        _csrf_origin_guard = imported_csrf_guard
        _ApiError = imported_api_error
    except Exception as exc:
        _IMPORT_ERROR = repr(exc)
        tb_lines = traceback.format_exc().strip().splitlines()
        _IMPORT_TRACEBACK = "\n".join(tb_lines[-18:])


_bootstrap_backend()


class _ApiPrefixNormalizer:
    """Normalize ASGI path to ``/api/...`` and unconditionally clear ``root_path``."""

    def __init__(self, inner_app: Any) -> None:
        self._inner = inner_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket"):
            path = str(scope.get("path") or "/")
            if not path.startswith("/"):
                path = "/" + path
            while path.startswith("/api/api/"):
                path = path[4:]
            if not (path == "/api" or path.startswith("/api/")):
                path = "/api" if path == "/" else f"/api{path}"
            scope = dict(scope)
            scope["path"] = path
            scope["root_path"] = ""
            if "raw_path" in scope:
                scope["raw_path"] = path.encode("latin-1", errors="ignore")
        await self._inner(scope, receive, send)


@asynccontextmanager
async def _lifespan(_outer: FastAPI):
    if _italk_app is not None:
        async with _italk_app.router.lifespan_context(_italk_app):
            yield
    else:
        yield


app = FastAPI(
    title="即席 iTALK · EdgeOne Cloud Functions",
    lifespan=_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

if _italk_app is not None:
    app.add_exception_handler(_ApiError, _api_error_handler)
    # Register CSRF middleware FIRST so _ApiPrefixNormalizer wraps OUTSIDE it.
    app.middleware("http")(_csrf_origin_guard)

    for _route in _italk_app.router.routes:
        if isinstance(_route, APIRoute) and _route.path.startswith("/api/"):
            app.router.routes.append(_route)

    @app.get("/api/_edgeone_probe")
    @app.get("/_edgeone_probe")
    async def _edgeone_probe(request: Request):
        return {
            "ok": True,
            "import_ok": True,
            "loader": _LOADER_USED,
            "routes": len(app.routes),
            "path": request.url.path,
            "root_path": request.scope.get("root_path", ""),
            "python": sys.version.split()[0],
        }

    # MUST be added last so it runs FIRST (outermost ASGI middleware).
    app.add_middleware(_ApiPrefixNormalizer)
else:

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    )
    async def _import_failure_diagnostics(full_path: str, request: Request):
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "import_ok": False,
                "loader": _LOADER_USED,
                "error": _IMPORT_ERROR,
                "traceback": _IMPORT_TRACEBACK,
                "python": sys.version.split()[0],
                "request_path": request.url.path,
                "full_path": full_path,
                "root_path": request.scope.get("root_path", ""),
                "this_file": str(_THIS_FILE),
                "sibling_files": _list_dir_safe(_THIS_DIR),
                "parent_files": _list_dir_safe(_THIS_DIR.parent),
            },
        )
