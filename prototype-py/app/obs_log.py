"""Lightweight structured JSON logging & per-request trace context.

Zero external dependencies; safe for local Uvicorn and EdgeOne Cloud Functions.
Never log API keys, raw audio bytes, or full user transcripts.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

_LOGGER_NAME = "italk.obs"
_logger = logging.getLogger(_LOGGER_NAME)
if not _logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(_handler)
    _logger.setLevel(logging.INFO)
    _logger.propagate = False

_trace_id_var: ContextVar[str] = ContextVar("italk_trace_id", default="")
_last_call_meta_var: ContextVar[dict[str, Any] | None] = ContextVar(
    "italk_last_call_meta", default=None
)


def new_trace_id() -> str:
    return uuid.uuid4().hex[:10]


def set_trace_id(trace_id: str) -> Any:
    return _trace_id_var.set(trace_id)


def reset_trace_id(token: Any) -> None:
    _trace_id_var.reset(token)


def get_trace_id() -> str:
    return _trace_id_var.get()


def record_last_model_meta(meta: dict[str, Any]) -> None:
    _last_call_meta_var.set(meta)


def pop_last_model_meta() -> dict[str, Any]:
    val = _last_call_meta_var.get() or {}
    _last_call_meta_var.set(None)
    return val


def extract_reasoning_tokens(usage: dict[str, Any] | None) -> int:
    if not isinstance(usage, dict):
        return 0
    det = usage.get("completion_tokens_details")
    if isinstance(det, dict):
        try:
            return int(det.get("reasoning_tokens") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def short_user_id(user_id: str | None) -> str:
    s = str(user_id or "")
    if len(s) <= 12:
        return s
    return s[:8] + "…"


def log_event(event: str, *, level: str = "info", **fields: Any) -> None:
    """Emit a single-line JSON log record to stdout."""
    try:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "event": event,
        }
        tid = fields.pop("trace_id", None) or get_trace_id()
        if tid:
            payload["trace_id"] = tid
        for k, v in fields.items():
            if v is not None:
                payload[k] = v
        line = json.dumps(payload, ensure_ascii=False, default=str)
        if level == "error":
            _logger.error(line)
        elif level == "warning":
            _logger.warning(line)
        else:
            _logger.info(line)
    except Exception:
        # Logging must never break application flow.
        pass
