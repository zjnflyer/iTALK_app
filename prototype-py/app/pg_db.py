"""PostgreSQL Data API implementation of iTALK business persistence (db.py).

Invoked only when ``db.is_pg_backend()`` is True (EdgeOne Makers production).
Pure domain constants and helpers are imported from ``db`` to keep a single
source of truth with the SQLite prototype.
"""

from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import db as _db
from . import pg_client, storage


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat(timespec="seconds")


def _ensure_profile_pg(user_id: str, today: date | None = None) -> None:
    nickname = "测试沙盒" if user_id == _db.TEST_SANDBOX_USER_ID else "即席练习者"
    today_str = (today or date.today()).isoformat()
    pg_client.upsert(
        "profiles",
        {
            "id": user_id,
            "nickname": nickname,
            "current_streak": 0,
            "longest_streak": 0,
            "streak_freeze_left": _db.SHIELD_START_GIFT,
            "xp_agility": 0,
            "xp_structure": 0,
            "xp_composure": 0,
            "quota_reset_date": today_str,
            "amethysts": _db.AMETHYST_START_GIFT,
            "energy": _db.ENERGY_MAX,
            "energy_reset_date": today_str,
            "ability_reward_level": 1,
            "streak_protected_date": None,
            "practice_language": "zh",
        },
        on_conflict="id",
        ignore_duplicates=True,
    )


def _reconcile_daily_state_pg(
    user_id: str,
    today: date | None = None,
    *,
    row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now_date = today or date.today()
    today_str = now_date.isoformat()
    if row is None:
        row = pg_client.select("profiles", {"id": f"eq.{user_id}"}, single=True)
    if not row:
        _ensure_profile_pg(user_id, today=now_date)
        row = pg_client.select("profiles", {"id": f"eq.{user_id}"}, single=True)
    if not row:
        raise RuntimeError(f"Failed to load profile for {user_id}")
    p = dict(row)
    updates: dict[str, Any] = {}

    energy = int(p.get("energy") if p.get("energy") is not None else _db.ENERGY_MAX)
    if p.get("energy_reset_date") != today_str:
        energy = _db.ENERGY_MAX
        updates["energy"] = energy
        updates["energy_reset_date"] = today_str
    elif energy < 0 or energy > _db.ENERGY_MAX:
        energy = max(0, min(_db.ENERGY_MAX, energy))
        updates["energy"] = energy

    if p.get("amethysts") is None:
        updates["amethysts"] = _db.AMETHYST_START_GIFT
    freeze_left = max(0, min(_db.SHIELD_MAX, int(p.get("streak_freeze_left") or 0)))
    if freeze_left != p.get("streak_freeze_left"):
        updates["streak_freeze_left"] = freeze_left

    ab = _db.compute_ability_metrics(
        p.get("xp_agility") or 0,
        p.get("xp_structure") or 0,
        p.get("xp_composure") or 0,
    )
    if p.get("ability_reward_level") is None:
        updates["ability_reward_level"] = ab["ability_int"]
    if p.get("practice_language") not in _db.VALID_PRACTICE_LANGUAGES:
        updates["practice_language"] = "zh"

    streak = int(p.get("current_streak") or 0)
    last_date_str = p.get("last_practice_date")
    protected_date_str = p.get("streak_protected_date")
    if streak > 0 and last_date_str:
        anchor_str = (
            max(last_date_str, protected_date_str)
            if protected_date_str
            else last_date_str
        )
        try:
            anchor_dt = date.fromisoformat(anchor_str)
        except ValueError:
            anchor_dt = now_date
        delta = (now_date - anchor_dt).days
        if delta >= 2:
            missed_days = delta - 1
            if freeze_left >= missed_days:
                freeze_left -= missed_days
                updates["streak_freeze_left"] = freeze_left
                updates["streak_protected_date"] = (now_date - timedelta(days=1)).isoformat()
            else:
                updates["streak_freeze_left"] = 0
                updates["current_streak"] = 0
                updates["streak_protected_date"] = None

    if updates:
        pg_client.update("profiles", updates, {"id": f"eq.{user_id}"})
        p.update(updates)
    return p


def _apply_ability_amethyst_reward_pg(user_id: str) -> dict[str, Any]:
    row = pg_client.select(
        "profiles",
        {
            "id": f"eq.{user_id}",
            "select": "xp_agility,xp_structure,xp_composure,amethysts,ability_reward_level",
        },
        single=True,
    )
    if not row:
        return {"amethyst_gained": 0, "ability_level_up": False, "old_int": 1, "new_int": 1}

    ab = _db.compute_ability_metrics(
        row.get("xp_agility") or 0,
        row.get("xp_structure") or 0,
        row.get("xp_composure") or 0,
    )
    old_int = max(1, int(row.get("ability_reward_level") or 1))
    new_int = ab["ability_int"]
    if new_int > old_int:
        levels_up = new_int - old_int
        gained = levels_up * _db.AMETHYST_LEVEL_UP_REWARD
        cur_am = int(row.get("amethysts") or 0)
        pg_client.update(
            "profiles",
            {
                "amethysts": cur_am + gained,
                "ability_reward_level": new_int,
            },
            {"id": f"eq.{user_id}"},
        )
        return {
            "amethyst_gained": gained,
            "ability_level_up": True,
            "old_int": old_int,
            "new_int": new_int,
            "ability_score": ab["ability_score"],
        }
    return {
        "amethyst_gained": 0,
        "ability_level_up": False,
        "old_int": old_int,
        "new_int": old_int,
        "ability_score": ab["ability_score"],
    }


def _enrich_profile_pg(
    profile: dict[str, Any],
    user_id: str,
    today: date | None = None,
    *,
    completed_today: bool | None = None,
) -> dict[str, Any]:
    today_str = (today or date.today()).isoformat()
    if completed_today is None:
        completed_today = (
            pg_client.count(
                "practice_sessions",
                {"user_id": f"eq.{user_id}", "session_date": f"eq.{today_str}"},
            )
            > 0
        )
    ab = _db.compute_ability_metrics(
        profile.get("xp_agility") or 0,
        profile.get("xp_structure") or 0,
        profile.get("xp_composure") or 0,
    )
    profile["completed_today"] = completed_today
    profile["amethysts"] = max(
        0,
        int(profile.get("amethysts") if profile.get("amethysts") is not None else _db.AMETHYST_START_GIFT),
    )
    profile["energy"] = max(
        0,
        min(_db.ENERGY_MAX, int(profile.get("energy") if profile.get("energy") is not None else _db.ENERGY_MAX)),
    )
    profile["energy_max"] = _db.ENERGY_MAX
    profile["practice_energy_cost"] = _db.PRACTICE_ENERGY_COST
    profile["streak_freeze_left"] = max(0, min(_db.SHIELD_MAX, int(profile.get("streak_freeze_left") or 0)))
    profile["streak_freeze_max"] = _db.SHIELD_MAX
    profile["ability_score"] = ab["ability_score"]
    profile["ability_int"] = ab["ability_int"]
    profile["next_ability_int"] = ab["next_ability_int"]
    profile["ability_progress"] = ab["ability_progress"]
    lang_val = profile.get("practice_language")
    profile["practice_language"] = lang_val if lang_val in _db.VALID_PRACTICE_LANGUAGES else "zh"
    profile["levels"] = {
        "agility": _db._xp_to_level(int(profile.get("xp_agility") or 0)),
        "structure": _db._xp_to_level(int(profile.get("xp_structure") or 0)),
        "composure": _db._xp_to_level(int(profile.get("xp_composure") or 0)),
    }
    return profile


def get_profile(user_id: str, *, today: date | None = None) -> dict[str, Any]:
    profile = _reconcile_daily_state_pg(user_id, today=today)
    return _enrich_profile_pg(profile, user_id, today=today)


def update_user_settings(user_id: str, *, practice_language: str | None = None) -> dict[str, Any]:
    if practice_language is not None:
        norm = str(practice_language).strip().lower()
        if norm not in _db.VALID_PRACTICE_LANGUAGES:
            raise ValueError(f"不支持的练习语言选项：{practice_language}")
        _reconcile_daily_state_pg(user_id)
        pg_client.update("profiles", {"practice_language": norm}, {"id": f"eq.{user_id}"})
    return get_profile(user_id)


def consume_practice_energy(user_id: str, *, cost: int, today: date | None = None) -> dict[str, Any]:
    p = _reconcile_daily_state_pg(user_id, today=today)
    current_energy = int(p.get("energy") or 0)
    if current_energy < cost:
        raise ValueError(
            f"能量值不足（当前 {current_energy}/{_db.ENERGY_MAX}），开始一次 3 分钟练习需消耗 {cost} 点能量。"
        )
    pg_client.update("profiles", {"energy": current_energy - cost}, {"id": f"eq.{user_id}"})
    updated_profile = get_profile(user_id, today=today)
    return {
        "started": True,
        "energy_spent": cost,
        "profile": updated_profile,
        "shop_items": _db.list_shop_items(user_id, profile=updated_profile),
    }


def purchase_item(item_key: str, quantity: int = 1, *, user_id: str, today: date | None = None) -> dict[str, Any]:
    qty = int(quantity)
    if qty < 1:
        raise ValueError("购买数量必须大于 0。")
    now_date = today or date.today()
    res = pg_client.rpc(
        "rpc_purchase_item",
        {
            "p_user_id": user_id,
            "p_item_key": item_key,
            "p_qty": qty,
            "p_today": now_date.isoformat(),
            "p_yesterday": (now_date - timedelta(days=1)).isoformat(),
        },
    )
    if not isinstance(res, dict) or not res.get("ok"):
        raise ValueError(str((res or {}).get("error") or "购买失败，请稍后重试。"))
    updated_profile = get_profile(user_id, today=today)
    return {
        "purchased": True,
        "item_key": item_key,
        "quantity": qty,
        "cost": int(res.get("cost") or 0),
        "profile": updated_profile,
        "shop_items": _db.list_shop_items(user_id, profile=updated_profile),
    }


def tune_profile_economy(
    *,
    user_id: str,
    energy: int | None = None,
    amethysts: int | None = None,
    amethysts_delta: int | None = None,
    streak_freeze_left: int | None = None,
    xp_delta: int | None = None,
) -> dict[str, Any]:
    p = _reconcile_daily_state_pg(user_id)
    updates: dict[str, Any] = {}
    if energy is not None:
        updates["energy"] = max(0, min(_db.ENERGY_MAX, int(energy)))
        updates["energy_reset_date"] = date.today().isoformat()
    if amethysts is not None:
        updates["amethysts"] = max(0, int(amethysts))
    elif amethysts_delta is not None:
        cur_am = int(p.get("amethysts") if p.get("amethysts") is not None else _db.AMETHYST_START_GIFT)
        updates["amethysts"] = max(0, cur_am + int(amethysts_delta))
    if streak_freeze_left is not None:
        updates["streak_freeze_left"] = max(0, min(_db.SHIELD_MAX, int(streak_freeze_left)))
    if xp_delta is not None and int(xp_delta) != 0:
        d = int(xp_delta)
        updates["xp_agility"] = max(0, int(p.get("xp_agility") or 0) + d)
        updates["xp_structure"] = max(0, int(p.get("xp_structure") or 0) + d)
        updates["xp_composure"] = max(0, int(p.get("xp_composure") or 0) + d)
    amethyst_reward: dict[str, Any] = {"amethyst_gained": 0, "ability_level_up": False}
    if updates:
        pg_client.update("profiles", updates, {"id": f"eq.{user_id}"})
        if xp_delta is not None and int(xp_delta) > 0:
            amethyst_reward = _apply_ability_amethyst_reward_pg(user_id)
    return {"profile": get_profile(user_id), "amethyst_reward": amethyst_reward}


def save_practice_session(
    *,
    practice_type: str,
    prompt_payload: dict[str, Any],
    transcript_segments: list[dict[str, Any]],
    acoustic_summary: dict[str, Any],
    ai_feedback: dict[str, Any],
    highlight_clip_url: str | None,
    improve_clip_url: str | None,
    warmup_type: str | None = None,
    warmup_metrics: dict[str, Any] | None = None,
    user_id: str,
) -> dict[str, Any]:
    session_id = str(uuid.uuid4())
    today = date.today()
    today_str = today.isoformat()

    scores = ai_feedback.get("scores", {})
    fluency = int(scores.get("fluency", 70))
    structure = int(scores.get("structure", 70))
    presence = int(scores.get("presence", 70))
    vocal = int(scores.get("vocal_energy", 70))

    agility_gain = max(8, round((fluency + vocal) / 10))
    if practice_type in ("M06", "M10"):
        agility_gain += 6
    structure_gain = max(8, round(structure / 5))
    if practice_type == "M07":
        structure_gain += 6
    composure_gain = max(8, round((presence + fluency) / 10))
    if practice_type in ("M09", "M19"):
        composure_gain += 6

    p = _reconcile_daily_state_pg(user_id, today=today)
    pg_client.insert(
        "practice_sessions",
        {
            "id": session_id,
            "user_id": user_id,
            "session_date": today_str,
            "warmup_type": warmup_type,
            "warmup_metrics": json.dumps(warmup_metrics, ensure_ascii=False) if warmup_metrics else None,
            "practice_type": practice_type,
            "prompt_payload": json.dumps(prompt_payload, ensure_ascii=False),
            "transcript_segments": json.dumps(transcript_segments, ensure_ascii=False),
            "acoustic_summary": json.dumps(acoustic_summary, ensure_ascii=False),
            "ai_feedback": json.dumps(ai_feedback, ensure_ascii=False),
            "highlight_clip_url": highlight_clip_url,
            "improve_clip_url": improve_clip_url,
            "created_at": _utc_now_iso(),
        },
    )

    last_date_str = p.get("last_practice_date")
    protected_date_str = p.get("streak_protected_date")
    streak = int(p.get("current_streak") or 0)
    longest = int(p.get("longest_streak") or 0)
    freeze_left = int(p.get("streak_freeze_left") or 0)

    if last_date_str == today_str:
        pass
    elif streak > 0 and last_date_str is not None:
        anchor_str = max(last_date_str, protected_date_str) if protected_date_str else last_date_str
        delta = (today - date.fromisoformat(anchor_str)).days
        streak = streak + 1 if delta == 1 else 1
    else:
        streak = 1

    longest = max(longest, streak)
    quota_used = int(p.get("daily_quota_used") or 0)
    quota_used = 1 if p.get("quota_reset_date") != today_str else quota_used + 1

    pg_client.update(
        "profiles",
        {
            "current_streak": streak,
            "longest_streak": longest,
            "streak_freeze_left": freeze_left,
            "streak_protected_date": None,
            "xp_agility": int(p.get("xp_agility") or 0) + agility_gain,
            "xp_structure": int(p.get("xp_structure") or 0) + structure_gain,
            "xp_composure": int(p.get("xp_composure") or 0) + composure_gain,
            "last_practice_date": today_str,
            "daily_quota_used": quota_used,
            "quota_reset_date": today_str,
        },
        {"id": f"eq.{user_id}"},
    )
    amethyst_reward = _apply_ability_amethyst_reward_pg(user_id)
    return {
        "session_id": session_id,
        "xp_gains": {
            "agility": agility_gain,
            "structure": structure_gain,
            "composure": composure_gain,
        },
        "amethyst_reward": amethyst_reward,
        "profile": get_profile(user_id, today=today),
    }


def save_reflection(
    session_id: str,
    reflection_good: str,
    reflection_next_focus: str,
    *,
    user_id: str | None = None,
) -> dict[str, Any] | None:
    filters: dict[str, str] = {"id": f"eq.{session_id}"}
    if user_id is not None:
        filters["user_id"] = f"eq.{user_id}"
    rows = pg_client.update(
        "practice_sessions",
        {
            "reflection_good": reflection_good.strip(),
            "reflection_next_focus": reflection_next_focus.strip(),
        },
        filters,
        returning=True,
    )
    if not rows:
        return None
    return _db._deserialize_session(dict(rows[0]))


def update_session_summary_title(session_id: str, summary_title: str) -> bool:
    clean = (summary_title or "").strip()
    if not clean:
        return False
    row = pg_client.select(
        "practice_sessions",
        {"id": f"eq.{session_id}", "select": "ai_feedback"},
        single=True,
    )
    if not row:
        return False
    raw_fb = row.get("ai_feedback")
    try:
        fb = json.loads(raw_fb) if isinstance(raw_fb, str) else dict(raw_fb or {})
    except (TypeError, json.JSONDecodeError):
        fb = {}
    fb["summary_title"] = clean
    pg_client.update(
        "practice_sessions",
        {"ai_feedback": json.dumps(fb, ensure_ascii=False)},
        {"id": f"eq.{session_id}"},
    )
    return True


def list_recent_sessions(limit: int = 14, user_id: str = _db.DEFAULT_USER_ID) -> list[dict[str, Any]]:
    rows = pg_client.select(
        "practice_sessions",
        {
            "user_id": f"eq.{user_id}",
            "order": "created_at.desc",
            "limit": str(int(limit)),
        },
    ) or []
    return [_db._deserialize_session(dict(r)) for r in rows]


def get_week_sessions(user_id: str = _db.DEFAULT_USER_ID) -> tuple[str, list[dict[str, Any]]]:
    today = date.today()
    week_start_str = (today - timedelta(days=today.weekday())).isoformat()
    rows = pg_client.select(
        "practice_sessions",
        {
            "user_id": f"eq.{user_id}",
            "session_date": f"gte.{week_start_str}",
            "order": "created_at.asc",
        },
    ) or []
    return week_start_str, [_db._deserialize_session(dict(r)) for r in rows]


def get_cached_weekly_report(week_start: str, user_id: str = _db.DEFAULT_USER_ID) -> dict[str, Any] | None:
    row = pg_client.select(
        "weekly_reports",
        {"user_id": f"eq.{user_id}", "week_start": f"eq.{week_start}"},
        single=True,
    )
    if not row:
        return None
    d = dict(row)
    d["summary_metrics"] = json.loads(d["summary_metrics"]) if isinstance(d["summary_metrics"], str) else d["summary_metrics"]
    d["highlight_compare"] = json.loads(d["highlight_compare"]) if isinstance(d["highlight_compare"], str) else d["highlight_compare"]
    return d


def upsert_weekly_report(
    *,
    week_start: str,
    summary_metrics: dict[str, Any],
    highlight_compare: dict[str, Any],
    ai_weekly_advice: str,
    user_id: str = _db.DEFAULT_USER_ID,
) -> dict[str, Any]:
    pg_client.upsert(
        "weekly_reports",
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "week_start": week_start,
            "summary_metrics": json.dumps(summary_metrics, ensure_ascii=False),
            "highlight_compare": json.dumps(highlight_compare, ensure_ascii=False),
            "ai_weekly_advice": ai_weekly_advice,
            "created_at": _utc_now_iso(),
        },
        on_conflict="user_id,week_start",
    )
    return {
        "week_start": week_start,
        "summary_metrics": summary_metrics,
        "highlight_compare": highlight_compare,
        "ai_weekly_advice": ai_weekly_advice,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def _parse_combo_override_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    d = dict(row)
    d["combo"] = json.loads(d["combo_json"]) if isinstance(d["combo_json"], str) else d["combo_json"]
    return d


def get_daily_combo_override(combo_date: str | None = None, user_id: str = _db.DEFAULT_USER_ID) -> dict[str, Any] | None:
    d_str = combo_date or date.today().isoformat()
    row = pg_client.select(
        "daily_combo_overrides",
        {"user_id": f"eq.{user_id}", "combo_date": f"eq.{d_str}"},
        single=True,
    )
    return _parse_combo_override_row(row)


def save_daily_combo_override(
    *,
    combo_date: str,
    warmup_code: str,
    practice_code: str,
    combo: dict[str, Any],
    user_id: str = _db.DEFAULT_USER_ID,
) -> dict[str, Any]:
    existing = get_daily_combo_override(combo_date, user_id=user_id)
    next_count = int(existing["reroll_count"]) + 1 if existing else 1
    pg_client.upsert(
        "daily_combo_overrides",
        {
            "user_id": user_id,
            "combo_date": combo_date,
            "warmup_code": warmup_code,
            "practice_code": practice_code,
            "reroll_count": next_count,
            "combo_json": json.dumps(combo, ensure_ascii=False),
            "created_at": _utc_now_iso(),
        },
        on_conflict="user_id,combo_date",
    )
    return {"reroll_count": next_count, "combo": combo}


def set_daily_combo_override(
    *,
    combo_date: str,
    warmup_code: str,
    practice_code: str,
    combo: dict[str, Any],
    reroll_count: int = 0,
    user_id: str = _db.DEFAULT_USER_ID,
) -> dict[str, Any]:
    cnt = max(0, int(reroll_count))
    pg_client.upsert(
        "daily_combo_overrides",
        {
            "user_id": user_id,
            "combo_date": combo_date,
            "warmup_code": warmup_code,
            "practice_code": practice_code,
            "reroll_count": cnt,
            "combo_json": json.dumps(combo, ensure_ascii=False),
            "created_at": _utc_now_iso(),
        },
        on_conflict="user_id,combo_date",
    )
    return {"reroll_count": cnt, "combo": combo}


def reset_daily_reroll(combo_date: str | None = None, user_id: str = _db.DEFAULT_USER_ID) -> None:
    d_str = combo_date or date.today().isoformat()
    pg_client.delete(
        "daily_combo_overrides",
        {"user_id": f"eq.{user_id}", "combo_date": f"eq.{d_str}"},
    )


def reset_local_data(user_id: str = _db.DEFAULT_USER_ID, *, clear_timings: bool | None = None) -> dict[str, Any]:
    should_clear_timings = (user_id == _db.DEFAULT_USER_ID) if clear_timings is None else bool(clear_timings)
    _ensure_profile_pg(user_id)
    user_rows = pg_client.select(
        "practice_sessions",
        {"user_id": f"eq.{user_id}", "select": "highlight_clip_url,improve_clip_url"},
    ) or []
    clip_names = {
        Path(r[c]).name
        for r in user_rows
        for c in ("highlight_clip_url", "improve_clip_url")
        if r.get(c)
    }
    pg_client.delete("practice_sessions", {"user_id": f"eq.{user_id}"})
    pg_client.delete("weekly_reports", {"user_id": f"eq.{user_id}"})
    pg_client.delete("daily_combo_overrides", {"user_id": f"eq.{user_id}"})
    pg_client.delete("user_achievements", {"user_id": f"eq.{user_id}"})
    if should_clear_timings:
        pg_client.delete("analysis_timings", {"id": "neq."})
    today_iso = date.today().isoformat()
    pg_client.update(
        "profiles",
        {
            "current_streak": 0,
            "longest_streak": 0,
            "streak_freeze_left": _db.SHIELD_START_GIFT,
            "streak_protected_date": None,
            "xp_agility": 0,
            "xp_structure": 0,
            "xp_composure": 0,
            "last_practice_date": None,
            "daily_quota_used": 0,
            "quota_reset_date": today_iso,
            "amethysts": _db.AMETHYST_START_GIFT,
            "energy": _db.ENERGY_MAX,
            "energy_reset_date": today_iso,
            "ability_reward_level": 1,
            "practice_language": "zh",
            "best_twister_3rep_s": None,
        },
        {"id": f"eq.{user_id}"},
    )
    for clip_name in clip_names:
        storage.delete_clip(clip_name)
    return get_profile(user_id)


def record_twister_3rep_best(completion_s: float, *, user_id: str = _db.DEFAULT_USER_ID) -> float | None:
    val = round(float(completion_s), 2)
    if val <= 0:
        return None
    p = _reconcile_daily_state_pg(user_id)
    existing = p.get("best_twister_3rep_s")
    best = val if existing is None or float(existing) <= 0 else min(float(existing), val)
    pg_client.update("profiles", {"best_twister_3rep_s": round(best, 2)}, {"id": f"eq.{user_id}"})
    return round(best, 2)


_ACHIEVEMENT_SESSION_SELECT = (
    "session_date,warmup_type,warmup_metrics,practice_type,"
    "acoustic_summary,ai_feedback,reflection_good,reflection_next_focus"
)


def _fetch_achievement_sessions_pg(user_id: str) -> list[dict[str, Any]]:
    return pg_client.select(
        "practice_sessions",
        {
            "user_id": f"eq.{user_id}",
            "select": _ACHIEVEMENT_SESSION_SELECT,
            "order": "session_date.desc",
        },
    ) or []


def _compute_achievement_stats_pg(
    user_id: str,
    profile: dict[str, Any],
    *,
    session_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rows = _fetch_achievement_sessions_pg(user_id) if session_rows is None else session_rows

    total_sessions = len(rows)
    zero_apology_sessions = 0
    zero_filler_sessions = 0
    good_pause_sessions = 0
    vocal_charm_sessions = 0
    bluf_ace_sessions = 0
    max_avg_score = 0.0
    perfect_quad_sessions = 0
    distinct_warmups: set[str] = set()
    distinct_practices: set[str] = set()
    m10_passed = 0
    m19_passed = 0
    distinct_languages: set[str] = set()
    reflections_count = 0

    best_twister_3rep_s: float | None = None
    prof_tw = profile.get("best_twister_3rep_s")
    if prof_tw is not None:
        try:
            f_tw = float(prof_tw)
            if f_tw > 0:
                best_twister_3rep_s = f_tw
        except (TypeError, ValueError):
            pass

    for r in rows:
        w_type = (r.get("warmup_type") or "").upper()
        if w_type in ("M01", "M24", "M02"):
            distinct_warmups.add(w_type)
        p_type = (r.get("practice_type") or "").upper()
        if p_type in ("M06", "M07", "M09", "M10", "M19"):
            distinct_practices.add(p_type)

        if w_type == "M02" and r.get("warmup_metrics"):
            try:
                wm = json.loads(r["warmup_metrics"]) if isinstance(r["warmup_metrics"], str) else r["warmup_metrics"]
            except json.JSONDecodeError:
                wm = {}
            if isinstance(wm, dict):
                reps = int(wm.get("estimated_reps") or 0)
                acc = float(wm.get("accuracy_pct") or 0.0)
                cand = wm.get("speech_span_s") or wm.get("completion_s") or wm.get("duration_s")
                if reps >= 3 and acc >= 99.0 and cand is not None:
                    try:
                        cand_s = float(cand)
                        if cand_s > 0:
                            best_twister_3rep_s = (
                                cand_s if best_twister_3rep_s is None else min(best_twister_3rep_s, cand_s)
                            )
                    except (TypeError, ValueError):
                        pass

        try:
            ac = json.loads(r.get("acoustic_summary") or "{}") if isinstance(r.get("acoustic_summary"), str) else (r.get("acoustic_summary") or {})
        except json.JSONDecodeError:
            ac = {}
        try:
            fb = json.loads(r.get("ai_feedback") or "{}") if isinstance(r.get("ai_feedback"), str) else (r.get("ai_feedback") or {})
        except json.JSONDecodeError:
            fb = {}

        if not (fb.get("pre_apology_alert") or {}).get("triggered"):
            zero_apology_sessions += 1
        if "filler_words_count" in ac and int(ac.get("filler_words_count") or 0) == 0:
            dur_s = float(ac.get("duration_s") or ac.get("effective_speech_s") or 0)
            if dur_s >= 2.0 or int(ac.get("word_count") or 0) >= 6:
                zero_filler_sessions += 1
        valid_pauses = int(ac.get("valid_pause_count") or 0)
        pause_ratio = float(ac.get("valid_pause_ratio") or 0.0)
        if valid_pauses >= 2 and 0.05 <= pause_ratio <= 0.25:
            good_pause_sessions += 1

        scores = fb.get("scores") or {}
        vals = [int(scores.get(k) or 0) for k in ("fluency", "structure", "presence", "vocal_energy")]
        if any(vals):
            max_avg_score = max(max_avg_score, sum(vals) / 4.0)
            if all(v >= 85 for v in vals):
                perfect_quad_sessions += 1
        if int(scores.get("vocal_energy") or 0) >= 90 and ac.get("pitch_variation_level") == "balanced":
            vocal_charm_sessions += 1
        if (fb.get("structure_check") or {}).get("bluf_first_10s") and int(scores.get("structure") or 0) >= 80:
            bluf_ace_sessions += 1
        special = fb.get("special_mode_check") or {}
        if p_type == "M10" and special.get("passed"):
            m10_passed += 1
        if p_type == "M19" and special.get("passed"):
            m19_passed += 1
        lang = (ac.get("language") or "").lower()
        if lang in ("zh", "en"):
            distinct_languages.add(lang)
        if (r.get("reflection_good") or "").strip() or (r.get("reflection_next_focus") or "").strip():
            reflections_count += 1

    return {
        "total_sessions": total_sessions,
        "best_streak": max(int(profile.get("current_streak") or 0), int(profile.get("longest_streak") or 0)),
        "zero_apology_sessions": zero_apology_sessions,
        "zero_filler_sessions": zero_filler_sessions,
        "good_pause_sessions": good_pause_sessions,
        "vocal_charm_sessions": vocal_charm_sessions,
        "bluf_ace_sessions": bluf_ace_sessions,
        "max_avg_score": max_avg_score,
        "perfect_quad_sessions": perfect_quad_sessions,
        "ability_score": float(profile.get("ability_score") or 1.0),
        "distinct_warmups": len(distinct_warmups),
        "distinct_practices": len(distinct_practices),
        "m10_passed": m10_passed,
        "m19_passed": m19_passed,
        "distinct_languages": len(distinct_languages),
        "best_twister_3rep_s": round(best_twister_3rep_s, 2) if best_twister_3rep_s is not None else None,
        "reflections_count": reflections_count,
    }


def award_warmup_xp(warmup_type: str, score: int, user_id: str = _db.DEFAULT_USER_ID) -> dict[str, Any]:
    gain = max(5, min(10, round(int(score) / 12)))
    is_composure = warmup_type.upper() == "M24"
    col = "xp_composure" if is_composure else "xp_agility"
    dim_key = "composure" if is_composure else "agility"
    dim_label = "控场稳健" if is_composure else "临场敏捷"

    p = _reconcile_daily_state_pg(user_id)
    pg_client.update("profiles", {col: int(p.get(col) or 0) + gain}, {"id": f"eq.{user_id}"})
    amethyst_reward = _apply_ability_amethyst_reward_pg(user_id)
    return {
        "xp_gains": {
            "agility": 0 if is_composure else gain,
            "structure": 0,
            "composure": gain if is_composure else 0,
        },
        "primary_dimension": dim_key,
        "dimension_label": dim_label,
        "gain": gain,
        "amethyst_reward": amethyst_reward,
        "profile": get_profile(user_id),
    }


def list_achievements(
    user_id: str = _db.DEFAULT_USER_ID,
    *,
    profile: dict[str, Any] | None = None,
    unlocked_rows: list[dict[str, Any]] | None = None,
    session_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    prof = profile if profile is not None else get_profile(user_id)
    rows = (
        pg_client.select(
            "user_achievements",
            {"user_id": f"eq.{user_id}", "select": "achievement_key,unlocked_at"},
        ) or []
        if unlocked_rows is None
        else unlocked_rows
    )
    stats = _compute_achievement_stats_pg(user_id, prof, session_rows=session_rows)
    unlocked_map = {r["achievement_key"]: r["unlocked_at"] for r in rows}
    items: list[dict[str, Any]] = []
    for item in _db.ACHIEVEMENT_CATALOG:
        key = item["key"]
        is_unlocked = key in unlocked_map
        _, cur, pct = _db._evaluate_achievement_progress(key, stats, item["target"])
        if is_unlocked:
            cur = (cur if cur is not None else item["target"]) if item.get("comparison") == "lte" else item["target"]
            pct = 100
        items.append(
            {
                **item,
                "tone": _db.TIER_TONE_MAP.get(int(item.get("tier") or 1), item.get("tone") or "sage"),
                "icon_url": f"/static/assets/achievements/{key}.svg",
                "unlocked": is_unlocked,
                "unlocked_at": unlocked_map.get(key),
                "progress_current": cur,
                "progress_target": item["target"],
                "progress_pct": pct,
            }
        )
    return items


def evaluate_and_unlock_achievements(session_id: str | None = None, user_id: str = _db.DEFAULT_USER_ID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    del session_id
    profile = get_profile(user_id)
    stats = _compute_achievement_stats_pg(user_id, profile)
    existing_rows = pg_client.select(
        "user_achievements",
        {"user_id": f"eq.{user_id}", "select": "achievement_key"},
    ) or []
    existing_keys = {r["achievement_key"] for r in existing_rows}
    newly_unlocked_keys: list[str] = []
    for item in _db.ACHIEVEMENT_CATALOG:
        key = item["key"]
        if key in existing_keys:
            continue
        qualified, _, _ = _db._evaluate_achievement_progress(key, stats, item["target"])
        if qualified:
            newly_unlocked_keys.append(key)

    now_s = _utc_now_iso()
    for key in newly_unlocked_keys:
        pg_client.upsert(
            "user_achievements",
            {"user_id": user_id, "achievement_key": key, "unlocked_at": now_s},
            on_conflict="user_id,achievement_key",
            ignore_duplicates=True,
        )
    all_items = list_achievements(user_id, profile=profile)
    newly_unlocked = [a for a in all_items if a["key"] in set(newly_unlocked_keys)]
    return newly_unlocked, all_items


def record_analysis_timing(*, task_type: str, asr_engine: str, audio_duration_s: float, total_ms: int) -> None:
    if task_type not in ("warmup", "practice"):
        return
    if "fallback" in (asr_engine or "").lower():
        return
    pg_client.rpc(
        "rpc_record_analysis_timing",
        {
            "p_id": str(uuid.uuid4()),
            "p_task_type": task_type,
            "p_asr_engine": _db.normalize_asr_engine(asr_engine),
            "p_audio_duration_s": round(max(1.0, float(audio_duration_s or 1.0)), 2),
            "p_total_ms": max(500, min(90000, int(total_ms))),
        },
    )


def _fetch_latency_rows_pg(task_type: str, norm_engine: str) -> list[dict[str, Any]]:
    return pg_client.select(
        "analysis_timings",
        {
            "task_type": f"eq.{task_type}",
            "asr_engine": f"eq.{norm_engine}",
            "select": "audio_duration_s,total_ms",
            "order": "created_at.desc",
            "limit": "20",
        },
    ) or []


def _compute_latency_entry(p: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    k_prior = 2.0
    weighted_sum = k_prior * 1.0
    weight_total = k_prior
    for age, row in enumerate(rows):
        audio_s = max(1.0, float(row["audio_duration_s"]))
        actual_s = max(0.5, float(row["total_ms"]) / 1000.0)
        prior_pred_s = max(1.0, p["base_s"] + p["per_audio_s"] * audio_s)
        ratio = max(0.45, min(2.5, actual_s / prior_pred_s))
        w = 0.8 ** age
        weighted_sum += w * ratio
        weight_total += w
    return {
        **p,
        "scale_factor": round((weighted_sum / weight_total) * 1.08, 3),
        "sample_count": len(rows),
    }


def get_latency_model(active_engine: str | None = None) -> dict[str, Any]:
    norm_engine = _db.normalize_asr_engine(active_engine)
    priors = _db._LATENCY_PRIORS[norm_engine]
    pg_client._get_client()
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_warmup = pool.submit(_fetch_latency_rows_pg, "warmup", norm_engine)
        f_practice = pool.submit(_fetch_latency_rows_pg, "practice", norm_engine)
        warmup_rows = f_warmup.result()
        practice_rows = f_practice.result()
    return {
        "engine": norm_engine,
        "warmup": _compute_latency_entry(priors["warmup"], warmup_rows),
        "practice": _compute_latency_entry(priors["practice"], practice_rows),
    }


def get_bootstrap_data(
    user_id: str,
    *,
    active_engine: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Fetch all independent /api/bootstrap PG tables in a single parallel wave."""
    now_date = today or date.today()
    today_str = now_date.isoformat()
    norm_engine = _db.normalize_asr_engine(active_engine)
    priors = _db._LATENCY_PRIORS[norm_engine]

    # Ensure shared httpx.Client pool exists before fanning out across threads.
    pg_client._get_client()

    with ThreadPoolExecutor(max_workers=6) as pool:
        f_profile = pool.submit(pg_client.select, "profiles", {"id": f"eq.{user_id}"}, single=True)
        f_override = pool.submit(
            pg_client.select,
            "daily_combo_overrides",
            {"user_id": f"eq.{user_id}", "combo_date": f"eq.{today_str}"},
            single=True,
        )
        f_unlocked = pool.submit(
            pg_client.select,
            "user_achievements",
            {"user_id": f"eq.{user_id}", "select": "achievement_key,unlocked_at"},
        )
        f_sessions = pool.submit(_fetch_achievement_sessions_pg, user_id)
        f_lat_warmup = pool.submit(_fetch_latency_rows_pg, "warmup", norm_engine)
        f_lat_practice = pool.submit(_fetch_latency_rows_pg, "practice", norm_engine)

        raw_profile = f_profile.result()
        raw_override = f_override.result()
        unlocked_rows = f_unlocked.result() or []
        session_rows = f_sessions.result() or []
        warmup_rows = f_lat_warmup.result()
        practice_rows = f_lat_practice.result()

    reconciled = _reconcile_daily_state_pg(user_id, today=now_date, row=raw_profile)
    completed_today = any(r.get("session_date") == today_str for r in session_rows)
    profile = _enrich_profile_pg(reconciled, user_id, today=now_date, completed_today=completed_today)
    override = _parse_combo_override_row(raw_override)
    achievements = list_achievements(
        user_id,
        profile=profile,
        unlocked_rows=unlocked_rows,
        session_rows=session_rows,
    )
    latency_model = {
        "engine": norm_engine,
        "warmup": _compute_latency_entry(priors["warmup"], warmup_rows),
        "practice": _compute_latency_entry(priors["practice"], practice_rows),
    }
    return {
        "profile": profile,
        "override": override,
        "achievements": achievements,
        "latency_model": latency_model,
    }


def record_llm_usage(engine: str | None = None, usage: dict[str, Any] | None = None) -> None:
    del engine
    try:
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        day = (now + timedelta(hours=8)).date().isoformat()
        usage = usage if isinstance(usage, dict) else {}
        pg_client.rpc(
            "rpc_record_llm_usage",
            {
                "p_day": day,
                "p_now": now.isoformat(timespec="seconds"),
                "p_prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "p_completion_tokens": int(usage.get("completion_tokens") or 0),
            },
        )
    except Exception as exc:
        try:
            from . import obs_log

            obs_log.log_event("llm_usage_record_failed", level="warning", error=str(exc)[:160])
        except Exception:
            pass
        return


def record_analysis_log(entry: dict[str, Any]) -> None:
    try:
        now_s = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat(timespec="seconds")
        pg_client.insert(
            "analysis_logs",
            {
                "id": str(uuid.uuid4()),
                "trace_id": str(entry.get("trace_id") or "")[:32],
                "task_type": str(entry.get("task_type") or "")[:24],
                "mode_code": str(entry.get("mode_code") or "")[:16] or None,
                "user_id": str(entry.get("user_id") or "")[:64] or None,
                "attempt_id": str(entry.get("attempt_id") or "")[:64] or None,
                "status": str(entry.get("status") or "ok")[:16],
                "audio_duration_s": round(float(entry.get("audio_duration_s") or 0.0), 2),
                "asr_engine": str(entry.get("asr_engine") or "")[:80] or None,
                "asr_retried": 1 if entry.get("asr_retried") else 0,
                "asr_retry_mode": str(entry.get("asr_retry_mode") or "")[:32] or None,
                "asr_finish_reason": str(entry.get("asr_finish_reason") or "")[:32] or None,
                "asr_reasoning_tokens": int(entry.get("asr_reasoning_tokens") or 0),
                "text_reasoning_tokens": int(entry.get("text_reasoning_tokens") or 0),
                "dsp_ms": int(entry.get("dsp_ms") or 0),
                "asr_ms": int(entry.get("asr_ms") or 0),
                "asr_retry_ms": int(entry.get("asr_retry_ms") or 0),
                "text_ms": int(entry.get("text_ms") or 0),
                "clip_ms": int(entry.get("clip_ms") or 0),
                "db_ms": int(entry.get("db_ms") or 0),
                "total_ms": int(entry.get("total_ms") or 0),
                "error_code": str(entry.get("error_code") or "")[:64] or None,
                "error_msg": str(entry.get("error_msg") or "")[:480] or None,
                "created_at": now_s,
            },
        )
    except Exception as exc:
        try:
            from . import obs_log

            obs_log.log_event("analysis_log_write_failed", level="warning", error=str(exc)[:160])
        except Exception:
            pass


def mark_analysis_result_running(attempt_id: str, kind: str, user_id: str) -> None:
    """Idempotently mark an attempt/kind analysis as running (never overwrite a saved result)."""
    if not attempt_id or not kind:
        return
    try:
        existing = pg_client.select(
            "analysis_results",
            {
                "attempt_id": f"eq.{attempt_id}",
                "kind": f"eq.{kind}",
                "select": "status",
            },
            single=True,
        )
        if isinstance(existing, dict) and existing.get("status") == "done":
            return
        now_s = _utc_now_iso()
        pg_client.upsert(
            "analysis_results",
            {
                "attempt_id": attempt_id,
                "kind": kind,
                "user_id": user_id,
                "status": "running",
                "result_json": None,
                "error_code": None,
                "error_msg": None,
                "created_at": now_s,
                "updated_at": now_s,
            },
            "attempt_id,kind",
        )
    except Exception as exc:
        _log_result_store_failure("mark_running", exc)


def save_analysis_result(
    attempt_id: str, kind: str, user_id: str, result: dict[str, Any]
) -> None:
    """Persist final analysis JSON keyed by (attempt_id, kind) for recovery/idempotent retries."""
    if not attempt_id or not kind:
        return
    try:
        now_s = _utc_now_iso()
        pg_client.upsert(
            "analysis_results",
            {
                "attempt_id": attempt_id,
                "kind": kind,
                "user_id": user_id,
                "status": "done",
                "result_json": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                "error_code": None,
                "error_msg": None,
                "created_at": now_s,
                "updated_at": now_s,
            },
            "attempt_id,kind",
        )
        # Recovery is only useful for minutes after a request; keep the table bounded.
        cutoff = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=48)
        ).isoformat(timespec="seconds")
        pg_client.delete("analysis_results", {"updated_at": f"lt.{cutoff}"})
    except Exception as exc:
        _log_result_store_failure("save", exc)


def mark_analysis_result_failed(
    attempt_id: str, kind: str, user_id: str, error_code: str, error_msg: str
) -> None:
    if not attempt_id or not kind:
        return
    try:
        pg_client.update(
            "analysis_results",
            {
                "status": "failed",
                "error_code": str(error_code or "")[:64] or None,
                "error_msg": str(error_msg or "")[:240] or None,
                "updated_at": _utc_now_iso(),
            },
            {
                "attempt_id": f"eq.{attempt_id}",
                "kind": f"eq.{kind}",
                "user_id": f"eq.{user_id}",
                "status": "neq.done",
            },
        )
    except Exception as exc:
        _log_result_store_failure("mark_failed", exc)


def get_analysis_result(attempt_id: str, kind: str, user_id: str) -> dict[str, Any] | None:
    if not attempt_id or not kind or not user_id:
        return None
    try:
        row = pg_client.select(
            "analysis_results",
            {
                "attempt_id": f"eq.{attempt_id}",
                "kind": f"eq.{kind}",
                "user_id": f"eq.{user_id}",
                "select": "status,result_json,error_code,error_msg,updated_at",
            },
            single=True,
        )
        if not isinstance(row, dict):
            return None
        result = None
        raw = row.get("result_json")
        if raw:
            try:
                result = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                result = None
        return {
            "status": str(row.get("status") or "running"),
            "result": result,
            "error_code": row.get("error_code"),
            "error_msg": row.get("error_msg"),
            "updated_at": row.get("updated_at"),
        }
    except Exception as exc:
        _log_result_store_failure("get", exc)
        return None


def _log_result_store_failure(stage: str, exc: Exception) -> None:
    try:
        from . import obs_log

        obs_log.log_event(
            "analysis_result_store_failed",
            level="warning",
            stage=stage,
            error=str(exc)[:160],
        )
    except Exception:
        pass


def list_analysis_logs(limit: int = 40) -> list[dict[str, Any]]:
    clamped = max(1, min(100, int(limit or 40)))
    try:
        rows = pg_client.select(
            "analysis_logs",
            {
                "select": (
                    "trace_id,task_type,mode_code,user_id,attempt_id,status,"
                    "audio_duration_s,asr_engine,asr_retried,asr_retry_mode,"
                    "asr_finish_reason,asr_reasoning_tokens,text_reasoning_tokens,"
                    "dsp_ms,asr_ms,asr_retry_ms,text_ms,clip_ms,db_ms,total_ms,"
                    "error_code,error_msg,created_at"
                ),
                "order": "created_at.desc",
                "limit": str(clamped),
            },
        ) or []
        return rows if isinstance(rows, list) else []
    except Exception as exc:
        try:
            from . import obs_log

            obs_log.log_event("analysis_log_list_failed", level="warning", error=str(exc)[:160])
        except Exception:
            pass
        return []


def user_owns_clip(user_id: str, safe_name: str) -> bool:
    u1 = f"/api/clips/{safe_name}"
    u2 = f"/clips/{safe_name}"
    rows = pg_client.select(
        "practice_sessions",
        {
            "user_id": f"eq.{user_id}",
            "or": f"(highlight_clip_url.eq.{u1},highlight_clip_url.eq.{u2},improve_clip_url.eq.{u1},improve_clip_url.eq.{u2})",
            "select": "id",
            "limit": "1",
        },
    ) or []
    return len(rows) > 0


def count_user_sessions(user_id: str) -> int:
    return pg_client.count("practice_sessions", {"user_id": f"eq.{user_id}"})
