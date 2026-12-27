"""Shared API error type used by the user-system and LLM-guard modules."""

from __future__ import annotations


class ApiError(Exception):
    """An error that maps directly onto an HTTP JSON response."""

    def __init__(
        self,
        detail: str,
        status_code: int = 400,
        code: str = "",
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code
        self.retry_after = retry_after
