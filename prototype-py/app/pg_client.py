"""Lightweight PostgREST HTTPS Data API client for EdgeOne Makers PostgreSQL.

EdgeOne Makers PostgreSQL does not expose a direct TCP ``postgres://`` URI.
Applications talk to the managed HTTPS Data API using ``<PREFIX>_URL`` and
server-side ``<PREFIX>_SECRET_KEY`` (``service_role``, bypassing RLS).
"""

from __future__ import annotations

import os
from typing import Any

import httpx

_SYNC_CLIENT: httpx.Client | None = None


def _get_client() -> httpx.Client:
    """Reuse a keep-alive HTTP/TLS pool across sequential PostgREST calls."""
    global _SYNC_CLIENT
    if _SYNC_CLIENT is None or _SYNC_CLIENT.is_closed:
        _SYNC_CLIENT = httpx.Client(
            timeout=15.0,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
    return _SYNC_CLIENT


class PgApiError(RuntimeError):
    """Raised when the EdgeOne PostgreSQL Data API returns a non-2xx response."""

    def __init__(self, status_code: int, body: str) -> None:
        self.status_code = status_code
        self.body = body
        super().__init__(f"EdgeOne PG API HTTP {status_code}: {body[:240]}")


def _raw_url() -> str:
    return (
        os.getenv("ITALK_PG_URL")
        or os.getenv("MY_PG_URL")
        or ""
    ).strip()


def _secret_key() -> str:
    return (
        os.getenv("ITALK_PG_SECRET_KEY")
        or os.getenv("MY_PG_SECRET_KEY")
        or ""
    ).strip()


def normalize_rest_url(raw_url: str) -> str:
    """Return base PostgREST URL ending in ``/rest/v1`` without trailing slash."""
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/rest/v1"):
        return cleaned
    return f"{cleaned}/rest/v1"


def is_configured() -> bool:
    return bool(_raw_url() and _secret_key())


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    key = _secret_key()
    if not key:
        raise PgApiError(500, "ITALK_PG_SECRET_KEY is not configured")
    hdrs = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if extra:
        hdrs.update(extra)
    return hdrs


def _endpoint(path: str) -> str:
    base = normalize_rest_url(_raw_url())
    if not base:
        raise PgApiError(500, "ITALK_PG_URL is not configured")
    return f"{base}/{path.lstrip('/')}"


def _request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | list[tuple[str, Any]] | None = None,
    json_body: Any = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> Any:
    url = _endpoint(path)
    resp = _get_client().request(
        method,
        url,
        params=params,
        json=json_body,
        headers=_headers(extra_headers),
        timeout=timeout,
    )
    if resp.status_code >= 400:
        raise PgApiError(resp.status_code, resp.text)
    if not resp.content:
        return None
    try:
        return resp.json()
    except ValueError:
        return resp.text


def select(
    table: str,
    params: dict[str, Any] | list[tuple[str, Any]] | None = None,
    *,
    single: bool = False,
) -> Any:
    """Query rows from a bare table name (no schema prefix)."""
    extra = {"Accept": "application/vnd.pgrst.object+json"} if single else None
    try:
        return _request("GET", table, params=params, extra_headers=extra)
    except PgApiError as exc:
        if single and exc.status_code == 406:
            return None
        raise


def count(
    table: str,
    params: dict[str, Any] | list[tuple[str, Any]] | None = None,
) -> int:
    """Return exact row count matching filters using Prefer: count=exact."""
    url = _endpoint(table)
    q = dict(params) if isinstance(params, dict) else {}
    q.setdefault("select", "*")
    q.setdefault("limit", "1")
    resp = _get_client().get(
        url,
        params=q,
        headers=_headers({"Prefer": "count=exact", "Range-Unit": "items"}),
        timeout=15.0,
    )
    if resp.status_code >= 400:
        raise PgApiError(resp.status_code, resp.text)
    cr = resp.headers.get("content-range", "")
    if "/" in cr:
        total = cr.rsplit("/", 1)[-1].strip()
        if total.isdigit():
            return int(total)
    data = resp.json() if resp.content else []
    return len(data) if isinstance(data, list) else 0


def insert(
    table: str,
    row: dict[str, Any],
    *,
    returning: bool = False,
) -> Any:
    prefer = "return=representation" if returning else "return=minimal"
    return _request("POST", table, json_body=row, extra_headers={"Prefer": prefer})


def upsert(
    table: str,
    row: dict[str, Any],
    on_conflict: str,
    *,
    returning: bool = False,
    ignore_duplicates: bool = False,
) -> Any:
    resolution = "ignore-duplicates" if ignore_duplicates else "merge-duplicates"
    prefer = f"resolution={resolution}," + ("return=representation" if returning else "return=minimal")
    return _request(
        "POST",
        table,
        params={"on_conflict": on_conflict},
        json_body=row,
        extra_headers={"Prefer": prefer},
    )


def update(
    table: str,
    values: dict[str, Any],
    filters: dict[str, Any] | list[tuple[str, Any]],
    *,
    returning: bool = False,
) -> Any:
    prefer = "return=representation" if returning else "return=minimal"
    return _request(
        "PATCH",
        table,
        params=filters,
        json_body=values,
        extra_headers={"Prefer": prefer},
    )


def delete(
    table: str,
    filters: dict[str, Any] | list[tuple[str, Any]],
    *,
    returning: bool = False,
) -> Any:
    prefer = "return=representation" if returning else "return=minimal"
    return _request("DELETE", table, params=filters, extra_headers={"Prefer": prefer})


def rpc(fn_name: str, payload: dict[str, Any] | None = None) -> Any:
    return _request("POST", f"rpc/{fn_name}", json_body=payload or {})


def health_check() -> dict[str, Any]:
    """Verify connectivity to EdgeOne PostgreSQL and seed rows."""
    cfg = select("trial_config", {"id": "eq.1", "select": "id,signup_open"}, single=True)
    seats_total = count("trial_seats")
    return {
        "ok": True,
        "trial_config_present": cfg is not None,
        "seats_total": seats_total,
    }
