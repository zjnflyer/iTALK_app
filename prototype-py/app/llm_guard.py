"""Admission control around every LLM-backed evaluation.

Layers (see iTALK_User_System_Design.md):
1. ``practice/start`` atomically charges energy and creates a 15-minute
   ``practice_attempts`` row (global active-attempt cap).
2. warm-up / practice analyzes each claim their step exactly once per attempt.
3. A global pool of ``llm_slots`` (default 2) caps concurrent model pipelines;
   callers wait briefly, then get HTTP 429.
4. A daily ``llm_usage_daily.analyses_started`` budget (default 60) caps model
   spend for the day; expiry resets at Asia/Shanghai midnight.
5. Per-user daily analysis count and short-window rate limits add fairness.

All state is in SQLite (local prototype; production will use Makers PostgreSQL
with the same table semantics).
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

from . import auth, db
from .errors import ApiError

ACTIVE_ATTEMPT_CAP_DEFAULT = 8
ATTEMPT_TTL_DEFAULT = 900
LLM_CONCURRENCY_DEFAULT = 2
LLM_WAIT_DEFAULT = 20.0
SLOT_TTL_DEFAULT = 120
DAILY_BUDGET_DEFAULT = 60
USER_DAILY_ANALYSES_DEFAULT = 8


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _truthy(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, str(default))).strip())
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(str(os.getenv(name, str(default))).strip())
    except (TypeError, ValueError):
        return default


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).isoformat(timespec="seconds")


def _today_shanghai() -> str:
    return (_now() + timedelta(hours=8)).date().isoformat()


def _is_test_sandbox(user_id: str) -> bool:
    if os.getenv("ITALK_ENV", "").strip().lower() == "production":
        return False
    return user_id == db.TEST_SANDBOX_USER_ID and _truthy("ITALK_ALLOW_TEST_MODE", "0")


def _begin_immediate(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        # An implicit transaction may already be open; continue in it.
        pass


# ---------------------------------------------------------------------------
# Attempt lifecycle
# ---------------------------------------------------------------------------


def start_practice_attempt(user_id: str) -> dict[str, Any]:
    """Charge 5 energy + create the attempt atomically (or fail without charge)."""
    if db.is_pg_backend():
        from . import pg_llm_guard

        return pg_llm_guard.start_practice_attempt(user_id)
    db.init_db()
    max_active = max(1, _env_int("ITALK_MAX_ACTIVE_ATTEMPTS", ACTIVE_ATTEMPT_CAP_DEFAULT))
    ttl = max(30, _env_int("ITALK_ATTEMPT_TTL_S", ATTEMPT_TTL_DEFAULT))
    now = _now()
    now_s = _iso(now)
    expires_s = _iso(now + timedelta(seconds=ttl))
    attempt_id = uuid.uuid4().hex

    with db.get_conn() as conn:
        _begin_immediate(conn)
        try:
            p = db._reconcile_daily_state(conn, user_id)
            active = conn.execute(
                "SELECT COUNT(*) FROM practice_attempts WHERE expires_at > ?", (now_s,)
            ).fetchone()[0]
            if int(active) >= max_active:
                conn.rollback()
                raise ApiError(
                    "当前练习人数较多，请稍等片刻再开始。",
                    409,
                    "ATTEMPT_BUSY",
                    retry_after=10,
                )
            current_energy = int(p.get("energy") or 0)
            cost = db.PRACTICE_ENERGY_COST
            if current_energy < cost:
                conn.rollback()
                raise ApiError(
                    f"能量值不足（当前 {current_energy}/{db.ENERGY_MAX}），开始一次 3 分钟练习需消耗 {cost} 点能量。",
                    409,
                    "ENERGY_INSUFFICIENT",
                )
            conn.execute(
                "UPDATE profiles SET energy = energy - ? WHERE id = ?", (cost, user_id)
            )
            conn.execute(
                "INSERT INTO practice_attempts(id, account_id, created_at, expires_at) VALUES(?,?,?,?)",
                (attempt_id, user_id, now_s, expires_s),
            )
            conn.commit()
        except ApiError:
            raise
        except Exception:
            conn.rollback()
            raise

    profile = db.get_profile(user_id)
    return {
        "started": True,
        "energy_spent": db.PRACTICE_ENERGY_COST,
        "attempt_id": attempt_id,
        "attempt_expires_at": expires_s,
        "profile": profile,
        "shop_items": db.list_shop_items(user_id, profile=profile),
    }


def claim_attempt_step(attempt_id: str | None, user_id: str, kind: str) -> None:
    """Atomically mark a warmup/practice step as claimed; reject duplicates/expiry."""
    if db.is_pg_backend():
        from . import pg_llm_guard

        pg_llm_guard.claim_attempt_step(attempt_id, user_id, kind)
        return
    if kind not in ("warmup", "practice"):
        raise ValueError("invalid attempt kind")
    if not attempt_id:
        raise ApiError("缺少本次练习凭证，请回到首页重新开始。", 409, "ATTEMPT_REQUIRED")
    now_s = _iso()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM practice_attempts WHERE id = ? AND account_id = ?",
            (attempt_id, user_id),
        ).fetchone()
        if row is None:
            raise ApiError("本次练习凭证无效，请回到首页重新开始。", 409, "ATTEMPT_INVALID")
        if str(row["expires_at"]) <= now_s:
            raise ApiError("本次练习已超时，请回到首页重新开始。", 409, "ATTEMPT_EXPIRED")
        if kind == "practice" and not row["warmup_done_at"]:
            raise ApiError("请先完成 30 秒热身分析，再提交 90 秒实战。", 409, "WARMUP_REQUIRED")
        col = "warmup_claimed_at" if kind == "warmup" else "practice_claimed_at"
        cur = conn.execute(
            f"UPDATE practice_attempts SET {col} = ? "
            f"WHERE id = ? AND account_id = ? AND {col} IS NULL AND expires_at > ?",
            (now_s, attempt_id, user_id, now_s),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise ApiError("本次分析已提交过，请勿重复提交。", 409, "ATTEMPT_ALREADY_CLAIMED")


def mark_attempt_step_done(attempt_id: str | None, kind: str) -> None:
    if db.is_pg_backend():
        from . import pg_llm_guard

        pg_llm_guard.mark_attempt_step_done(attempt_id, kind)
        return
    if not attempt_id or kind not in ("warmup", "practice"):
        return
    col = "warmup_done_at" if kind == "warmup" else "practice_done_at"
    with db.get_conn() as conn:
        conn.execute(
            f"UPDATE practice_attempts SET {col} = ? WHERE id = ? AND {col} IS NULL",
            (_iso(), attempt_id),
        )
        conn.commit()


def release_attempt_claim(attempt_id: str | None, kind: str) -> None:
    if db.is_pg_backend():
        from . import pg_llm_guard

        pg_llm_guard.release_attempt_claim(attempt_id, kind)
        return
    if not attempt_id or kind not in ("warmup", "practice"):
        return
    col = "warmup_claimed_at" if kind == "warmup" else "practice_claimed_at"
    with db.get_conn() as conn:
        conn.execute(
            f"UPDATE practice_attempts SET {col} = NULL WHERE id = ? AND {col} IS NOT NULL",
            (attempt_id,),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# Global LLM concurrency slots
# ---------------------------------------------------------------------------


def _ensure_slot_rows(conn: sqlite3.Connection, count: int) -> None:
    for n in range(1, count + 1):
        conn.execute("INSERT OR IGNORE INTO llm_slots(slot_no) VALUES(?)", (n,))


def _try_acquire_slot(holder_id: str) -> int | None:
    if db.is_pg_backend():
        from . import pg_llm_guard

        return pg_llm_guard.try_acquire_slot(holder_id)
    capacity = max(1, _env_int("ITALK_LLM_CONCURRENCY", LLM_CONCURRENCY_DEFAULT))
    ttl = max(5, _env_int("ITALK_LLM_SLOT_TTL_S", SLOT_TTL_DEFAULT))
    now_s = _iso()
    expires_s = _iso(_now() + timedelta(seconds=ttl))
    with db.get_conn() as conn:
        _begin_immediate(conn)
        _ensure_slot_rows(conn, capacity)
        row = conn.execute(
            """
            SELECT slot_no FROM llm_slots
            WHERE slot_no <= ?
              AND (holder_id IS NULL OR expires_at IS NULL OR expires_at < ?)
            ORDER BY slot_no LIMIT 1
            """,
            (capacity, now_s),
        ).fetchone()
        if row is None:
            conn.rollback()
            return None
        cur = conn.execute(
            """
            UPDATE llm_slots SET holder_id = ?, expires_at = ?
            WHERE slot_no = ?
              AND (holder_id IS NULL OR expires_at IS NULL OR expires_at < ?)
            """,
            (holder_id, expires_s, row["slot_no"], now_s),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
        return int(row["slot_no"])


def release_llm_slot(slot_no: int | None, holder_id: str) -> None:
    if db.is_pg_backend():
        from . import pg_llm_guard

        pg_llm_guard.release_llm_slot(slot_no, holder_id)
        return
    if slot_no is None:
        return
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE llm_slots SET holder_id = NULL, expires_at = NULL WHERE slot_no = ? AND holder_id = ?",
            (slot_no, holder_id),
        )
        conn.commit()


async def wait_for_llm_slot(holder_id: str, *, max_wait_s: float | None = None) -> int | None:
    if max_wait_s is None:
        max_wait_s = max(0.0, _env_float("ITALK_LLM_WAIT_MAX_S", LLM_WAIT_DEFAULT))
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_wait_s
    sleep_s = 0.1 if max_wait_s < 1.0 else 0.5
    while True:
        slot = _try_acquire_slot(holder_id)
        if slot is not None:
            return slot
        if loop.time() >= deadline:
            return None
        await asyncio.sleep(sleep_s)


# ---------------------------------------------------------------------------
# Daily budget + per-user limit
# ---------------------------------------------------------------------------


def consume_daily_budget() -> bool:
    """Atomically consume one analysis unit; False when today's budget is spent."""
    if db.is_pg_backend():
        from . import pg_llm_guard

        return pg_llm_guard.consume_daily_budget()
    limit = _env_int("ITALK_DAILY_ANALYSIS_BUDGET", DAILY_BUDGET_DEFAULT)
    if limit <= 0:
        return False
    day = _today_shanghai()
    with db.get_conn() as conn:
        _begin_immediate(conn)
        conn.execute("INSERT OR IGNORE INTO llm_usage_daily(day, updated_at) VALUES(?, ?)", (day, _iso()))
        cur = conn.execute(
            "UPDATE llm_usage_daily SET analyses_started = analyses_started + 1, updated_at = ? "
            "WHERE day = ? AND analyses_started < ?",
            (_iso(), day, limit),
        )
        conn.commit()
        return cur.rowcount == 1


def mark_analysis_completed() -> None:
    if db.is_pg_backend():
        from . import pg_llm_guard

        pg_llm_guard.mark_analysis_completed()
        return
    day = _today_shanghai()
    with db.get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO llm_usage_daily(day, updated_at) VALUES(?, ?)", (day, _iso()))
        conn.execute(
            "UPDATE llm_usage_daily SET analyses_completed = analyses_completed + 1, updated_at = ? WHERE day = ?",
            (_iso(), day),
        )
        conn.commit()


def _user_daily_bucket(user_id: str) -> str:
    return f"analysis-day:{user_id}:{_today_shanghai()}"


def _user_daily_remaining(user_id: str) -> bool:
    limit = _env_int("ITALK_USER_DAILY_ANALYSES", USER_DAILY_ANALYSES_DEFAULT)
    used, _ = auth.get_rate_count(_user_daily_bucket(user_id), 86400)
    return used < limit


def _bump_user_daily(user_id: str) -> None:
    auth.bump_rate(_user_daily_bucket(user_id), 86400)


# ---------------------------------------------------------------------------
# Combined analysis permit (attempt claim + slot + budget + per-user limit)
# ---------------------------------------------------------------------------


async def acquire_analysis_permit(
    user_id: str,
    attempt_id: str | None,
    kind: str,
    *,
    enforce_attempt: bool = True,
) -> dict[str, Any]:
    if enforce_attempt:
        claim_attempt_step(attempt_id, user_id, kind)
    holder = uuid.uuid4().hex
    slot_no = await wait_for_llm_slot(holder)
    if slot_no is None:
        if enforce_attempt:
            release_attempt_claim(attempt_id, kind)
        raise ApiError(
            "当前排队人数较多，请稍后点击重试。",
            429,
            "LLM_BUSY",
            retry_after=10,
        )
    if not _user_daily_remaining(user_id):
        release_llm_slot(slot_no, holder)
        if enforce_attempt:
            release_attempt_claim(attempt_id, kind)
        raise ApiError("今日个人分析次数已达上限，明天再来继续练习吧。", 429, "USER_DAILY_LIMIT")
    if not consume_daily_budget():
        release_llm_slot(slot_no, holder)
        if enforce_attempt:
            release_attempt_claim(attempt_id, kind)
        raise ApiError(
            "今日试用算力已用完，明天 00:00 恢复，感谢理解！",
            503,
            "DAILY_BUDGET_EXHAUSTED",
        )
    _bump_user_daily(user_id)
    return {
        "holder": holder,
        "slot_no": slot_no,
        "attempt_id": attempt_id,
        "kind": kind,
        "enforce_attempt": enforce_attempt,
        "user_id": user_id,
    }


def finish_analysis_permit(permit: dict[str, Any], *, success: bool) -> None:
    try:
        if permit.get("enforce_attempt") and permit.get("kind") in ("warmup", "practice"):
            if success:
                mark_attempt_step_done(permit.get("attempt_id"), permit["kind"])
            else:
                release_attempt_claim(permit.get("attempt_id"), permit["kind"])
        if success:
            mark_analysis_completed()
    finally:
        release_llm_slot(permit.get("slot_no"), permit.get("holder", ""))


@asynccontextmanager
async def analysis_guard(
    user_id: str,
    attempt_id: str | None,
    kind: str,
    *,
    enforce_attempt: bool = True,
) -> AsyncIterator[dict[str, Any]]:
    """Context manager wrapping an LLM-backed evaluation with all guard layers."""
    permit = await acquire_analysis_permit(
        user_id, attempt_id, kind, enforce_attempt=enforce_attempt
    )
    try:
        yield permit
    except BaseException:
        finish_analysis_permit(permit, success=False)
        raise
    else:
        finish_analysis_permit(permit, success=True)


def is_sandbox_user(user_id: str) -> bool:
    """True when this request is the local test-mode sandbox (attempt optional)."""
    return _is_test_sandbox(user_id)
