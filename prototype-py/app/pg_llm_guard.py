"""PostgreSQL Data API + RPC implementation of LLM admission control."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from . import db, llm_guard as _lg, pg_client
from .errors import ApiError


def start_practice_attempt(user_id: str) -> dict[str, Any]:
    max_active = max(1, _lg._env_int("ITALK_MAX_ACTIVE_ATTEMPTS", _lg.ACTIVE_ATTEMPT_CAP_DEFAULT))
    ttl = max(30, _lg._env_int("ITALK_ATTEMPT_TTL_S", _lg.ATTEMPT_TTL_DEFAULT))
    now = _lg._now()
    now_s = _lg._iso(now)
    expires_s = _lg._iso(now + timedelta(seconds=ttl))
    attempt_id = uuid.uuid4().hex
    today = date.today()
    res = pg_client.rpc(
        "rpc_start_practice_attempt",
        {
            "p_user_id": user_id,
            "p_attempt_id": attempt_id,
            "p_now": now_s,
            "p_expires_at": expires_s,
            "p_today": today.isoformat(),
            "p_yesterday": (today - timedelta(days=1)).isoformat(),
            "p_max_active": max_active,
            "p_cost": db.PRACTICE_ENERGY_COST,
            "p_energy_max": db.ENERGY_MAX,
            "p_shield_max": db.SHIELD_MAX,
            "p_amethyst_gift": db.AMETHYST_START_GIFT,
            "p_shield_gift": db.SHIELD_START_GIFT,
        },
    )
    if not isinstance(res, dict) or not res.get("ok"):
        code = (res or {}).get("code")
        if code == "ATTEMPT_BUSY":
            raise ApiError("当前练习人数较多，请稍等片刻再开始。", 409, "ATTEMPT_BUSY", retry_after=10)
        cur_energy = int((res or {}).get("energy") or 0)
        raise ApiError(
            f"能量值不足（当前 {cur_energy}/{db.ENERGY_MAX}），开始一次 3 分钟练习需消耗 {db.PRACTICE_ENERGY_COST} 点能量。",
            409,
            "ENERGY_INSUFFICIENT",
        )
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
    if kind not in ("warmup", "practice"):
        raise ValueError("invalid attempt kind")
    if not attempt_id:
        raise ApiError("缺少本次练习凭证，请回到首页重新开始。", 409, "ATTEMPT_REQUIRED")
    res = pg_client.rpc(
        "rpc_claim_attempt_step",
        {
            "p_attempt_id": attempt_id,
            "p_user_id": user_id,
            "p_kind": kind,
            "p_now": _lg._iso(),
        },
    )
    if isinstance(res, dict) and res.get("ok"):
        return
    code = (res or {}).get("code", "ATTEMPT_INVALID")
    messages = {
        "ATTEMPT_REQUIRED": "缺少本次练习凭证，请回到首页重新开始。",
        "ATTEMPT_INVALID": "本次练习凭证无效，请回到首页重新开始。",
        "ATTEMPT_EXPIRED": "本次练习已超时，请回到首页重新开始。",
        "WARMUP_REQUIRED": "请先完成 30 秒热身分析，再提交 90 秒实战。",
        "ATTEMPT_ALREADY_CLAIMED": "本次分析已提交过，请勿重复提交。",
    }
    raise ApiError(messages.get(code, "本次练习凭证无效，请回到首页重新开始。"), 409, code)


def mark_attempt_step_done(attempt_id: str | None, kind: str) -> None:
    if not attempt_id or kind not in ("warmup", "practice"):
        return
    col = "warmup_done_at" if kind == "warmup" else "practice_done_at"
    pg_client.update(
        "practice_attempts",
        {col: _lg._iso()},
        {"id": f"eq.{attempt_id}", col: "is.null"},
    )


def release_attempt_claim(attempt_id: str | None, kind: str) -> None:
    if not attempt_id or kind not in ("warmup", "practice"):
        return
    col = "warmup_claimed_at" if kind == "warmup" else "practice_claimed_at"
    pg_client.update(
        "practice_attempts",
        {col: None},
        {"id": f"eq.{attempt_id}", col: "not.is.null"},
    )


def try_acquire_slot(holder_id: str) -> int | None:
    capacity = max(1, _lg._env_int("ITALK_LLM_CONCURRENCY", _lg.LLM_CONCURRENCY_DEFAULT))
    ttl = max(5, _lg._env_int("ITALK_LLM_SLOT_TTL_S", _lg.SLOT_TTL_DEFAULT))
    now_s = _lg._iso()
    expires_s = _lg._iso(_lg._now() + timedelta(seconds=ttl))
    slot_no = pg_client.rpc(
        "rpc_acquire_llm_slot",
        {
            "p_holder_id": holder_id,
            "p_now": now_s,
            "p_expires_at": expires_s,
            "p_capacity": capacity,
        },
    )
    return int(slot_no) if slot_no is not None else None


def release_llm_slot(slot_no: int | None, holder_id: str) -> None:
    if slot_no is None:
        return
    pg_client.update(
        "llm_slots",
        {"holder_id": None, "expires_at": None},
        {"slot_no": f"eq.{int(slot_no)}", "holder_id": f"eq.{holder_id}"},
    )


def consume_daily_budget() -> bool:
    limit = _lg._env_int("ITALK_DAILY_ANALYSIS_BUDGET", _lg.DAILY_BUDGET_DEFAULT)
    if limit <= 0:
        return False
    res = pg_client.rpc(
        "rpc_consume_daily_budget",
        {
            "p_day": _lg._today_shanghai(),
            "p_now": _lg._iso(),
            "p_limit": limit,
        },
    )
    return bool(res)


def mark_analysis_completed() -> None:
    pg_client.rpc(
        "rpc_mark_analysis_completed",
        {"p_day": _lg._today_shanghai(), "p_now": _lg._iso()},
    )
