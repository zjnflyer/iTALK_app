"""Local SQLite persistence aligned 1:1 with the Supabase PostgreSQL schema."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CLIPS_DIR = DATA_DIR / "clips"
DB_PATH = DATA_DIR / "italk.db"

DEFAULT_USER_ID = "local-mvp-user"
TEST_SANDBOX_USER_ID = "test-sandbox-user"

# Gamification & Item Economy Constants
ENERGY_MAX = 5
PRACTICE_ENERGY_COST = 5
AMETHYST_START_GIFT = 5
AMETHYST_LEVEL_UP_REWARD = 5
SHIELD_START_GIFT = 1
SHIELD_MAX = 2
SHIELD_PRICE = 5
ENERGY_PRICE_PER_POINT = 1
VALID_PRACTICE_LANGUAGES = ("zh", "random", "en")


def compute_ability_metrics(
    xp_agility: int,
    xp_structure: int,
    xp_composure: int,
) -> dict[str, Any]:
    """Compute Impromptu Ability Score = average of the 3 expression abilities (1 decimal place)."""
    ag = 1.0 + max(0, int(xp_agility or 0)) / 100.0
    st = 1.0 + max(0, int(xp_structure or 0)) / 100.0
    co = 1.0 + max(0, int(xp_composure or 0)) / 100.0
    score = round((ag + st + co) / 3.0, 1)
    ability_int = int(math.floor(score + 1e-9))
    progress = round(max(0.0, min(0.99, score - ability_int)), 2)
    return {
        "ability_score": score,
        "ability_int": ability_int,
        "next_ability_int": ability_int + 1,
        "ability_progress": progress,
    }


def _ensure_profile(conn: sqlite3.Connection, user_id: str, today: date | None = None) -> None:
    nickname = "测试沙盒" if user_id == TEST_SANDBOX_USER_ID else "即席练习者"
    today_str = (today or date.today()).isoformat()
    conn.execute(
        """
        INSERT OR IGNORE INTO profiles (
          id, nickname, current_streak, longest_streak, streak_freeze_left,
          xp_agility, xp_structure, xp_composure, quota_reset_date,
          amethysts, energy, energy_reset_date, ability_reward_level, streak_protected_date,
          practice_language
        )
        VALUES (?, ?, 0, 0, ?, 0, 0, 0, ?, ?, ?, ?, 1, NULL, 'zh')
        """,
        (
            user_id,
            nickname,
            SHIELD_START_GIFT,
            today_str,
            AMETHYST_START_GIFT,
            ENERGY_MAX,
            today_str,
        ),
    )


def is_pg_backend() -> bool:
    """Return True when persistence should use EdgeOne Makers PostgreSQL Data API."""
    mode = os.getenv("ITALK_DB_BACKEND", "").strip().lower()
    if mode == "sqlite":
        return False
    if mode in ("pg", "postgres", "postgresql"):
        return True
    from . import pg_client

    return pg_client.is_configured()


def ensure_dirs() -> None:
    if is_pg_backend():
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    if is_pg_backend():
        return
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS profiles (
              id TEXT PRIMARY KEY,
              nickname TEXT DEFAULT '即席练习者',
              current_streak INT DEFAULT 0,
              longest_streak INT DEFAULT 0,
              streak_freeze_left INT DEFAULT 1,
              xp_agility INT DEFAULT 0,
              xp_structure INT DEFAULT 0,
              xp_composure INT DEFAULT 0,
              last_practice_date TEXT,
              daily_quota_used INT DEFAULT 0,
              quota_reset_date TEXT,
              amethysts INT DEFAULT 5,
              energy INT DEFAULT 5,
              energy_reset_date TEXT,
              ability_reward_level INT DEFAULT 1,
              streak_protected_date TEXT,
              practice_language TEXT DEFAULT 'zh',
              best_twister_3rep_s REAL,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS practice_sessions (
              id TEXT PRIMARY KEY,
              user_id TEXT NOT NULL,
              session_date TEXT NOT NULL,
              warmup_type TEXT,
              warmup_metrics TEXT,
              practice_type TEXT NOT NULL,
              prompt_payload TEXT NOT NULL,
              transcript_segments TEXT NOT NULL,
              acoustic_summary TEXT NOT NULL,
              ai_feedback TEXT NOT NULL,
              highlight_clip_url TEXT,
              improve_clip_url TEXT,
              reflection_good TEXT,
              reflection_next_focus TEXT,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS weekly_reports (
              id TEXT PRIMARY KEY,
              user_id TEXT NOT NULL,
              week_start TEXT NOT NULL,
              summary_metrics TEXT NOT NULL,
              highlight_compare TEXT NOT NULL,
              ai_weekly_advice TEXT NOT NULL,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP,
              UNIQUE(user_id, week_start)
            );

            CREATE TABLE IF NOT EXISTS daily_combo_overrides (
              user_id TEXT NOT NULL,
              combo_date TEXT NOT NULL,
              warmup_code TEXT NOT NULL,
              practice_code TEXT NOT NULL,
              reroll_count INT DEFAULT 1,
              combo_json TEXT NOT NULL,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP,
              PRIMARY KEY (user_id, combo_date)
            );

            CREATE TABLE IF NOT EXISTS user_achievements (
              user_id TEXT NOT NULL,
              achievement_key TEXT NOT NULL,
              unlocked_at TEXT DEFAULT CURRENT_TIMESTAMP,
              PRIMARY KEY (user_id, achievement_key)
            );

            CREATE TABLE IF NOT EXISTS analysis_timings (
              id TEXT PRIMARY KEY,
              task_type TEXT NOT NULL,
              asr_engine TEXT NOT NULL,
              audio_duration_s REAL NOT NULL,
              total_ms INT NOT NULL,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS analysis_logs (
              id TEXT PRIMARY KEY,
              trace_id TEXT NOT NULL,
              task_type TEXT NOT NULL,
              mode_code TEXT,
              user_id TEXT,
              attempt_id TEXT,
              status TEXT NOT NULL,
              audio_duration_s REAL DEFAULT 0,
              asr_engine TEXT,
              asr_retried INTEGER DEFAULT 0,
              asr_retry_mode TEXT,
              asr_finish_reason TEXT,
              asr_reasoning_tokens INTEGER DEFAULT 0,
              text_reasoning_tokens INTEGER DEFAULT 0,
              dsp_ms INTEGER DEFAULT 0,
              asr_ms INTEGER DEFAULT 0,
              asr_retry_ms INTEGER DEFAULT 0,
              text_ms INTEGER DEFAULT 0,
              clip_ms INTEGER DEFAULT 0,
              db_ms INTEGER DEFAULT 0,
              total_ms INTEGER DEFAULT 0,
              error_code TEXT,
              error_msg TEXT,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_analysis_logs_created
              ON analysis_logs(created_at DESC);

            CREATE TABLE IF NOT EXISTS analysis_results (
              attempt_id TEXT NOT NULL,
              kind TEXT NOT NULL,
              user_id TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'running',
              result_json TEXT,
              error_code TEXT,
              error_msg TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (attempt_id, kind)
            );
            CREATE INDEX IF NOT EXISTS idx_analysis_results_user_updated
              ON analysis_results(user_id, updated_at DESC);
            """
        )

        # ------------------------------------------------------------------
        # User system v1: accounts, gesture auth, sessions, trial seats,
        # guest trials, LLM concurrency/try limits.  See
        # iTALK_User_System_Design.md (SSOT).
        # ------------------------------------------------------------------
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
              id TEXT PRIMARY KEY,
              role TEXT NOT NULL DEFAULT 'user',
              username TEXT UNIQUE,
              email TEXT NOT NULL,
              email_canonical TEXT NOT NULL UNIQUE,
              status TEXT NOT NULL DEFAULT 'active',
              gesture_hash TEXT,
              gesture_salt TEXT,
              gesture_updated_at TEXT,
              signup_device_hash TEXT,
              signup_ip_hash TEXT,
              signup_ua_hash TEXT,
              flags TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              last_login_at TEXT
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_device_active
              ON accounts(signup_device_hash)
              WHERE signup_device_hash IS NOT NULL AND status != 'disabled';

            CREATE TABLE IF NOT EXISTS trial_seats (
              seat_no INTEGER PRIMARY KEY,
              account_id TEXT UNIQUE,
              assigned_at TEXT
            );

            CREATE TABLE IF NOT EXISTS trial_config (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              signup_open INTEGER NOT NULL DEFAULT 0,
              invite_code_hash TEXT,
              invite_expires_at TEXT,
              asr_engine TEXT DEFAULT 'auto',
              updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS email_otps (
              id TEXT PRIMARY KEY,
              email_canonical TEXT NOT NULL,
              purpose TEXT NOT NULL,
              code_hash TEXT NOT NULL,
              expires_at TEXT NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 0,
              consumed_at TEXT,
              created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_email_otps_lookup
              ON email_otps(email_canonical, purpose, created_at);

            CREATE TABLE IF NOT EXISTS auth_sessions (
              token_hash TEXT PRIMARY KEY,
              account_id TEXT NOT NULL,
              created_at TEXT NOT NULL,
              expires_at TEXT NOT NULL,
              revoked_at TEXT,
              ip_hash TEXT,
              last_seen_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_auth_sessions_account
              ON auth_sessions(account_id);

            CREATE TABLE IF NOT EXISTS rate_limits (
              bucket TEXT PRIMARY KEY,
              window_start TEXT NOT NULL,
              count INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS login_guards (
              guard_key TEXT PRIMARY KEY,
              fail_count INTEGER NOT NULL DEFAULT 0,
              locked_until TEXT
            );

            CREATE TABLE IF NOT EXISTS practice_attempts (
              id TEXT PRIMARY KEY,
              account_id TEXT NOT NULL,
              created_at TEXT NOT NULL,
              expires_at TEXT NOT NULL,
              warmup_claimed_at TEXT,
              warmup_done_at TEXT,
              practice_claimed_at TEXT,
              practice_done_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_attempts_account
              ON practice_attempts(account_id, expires_at);
            CREATE INDEX IF NOT EXISTS idx_attempts_expires
              ON practice_attempts(expires_at);

            CREATE TABLE IF NOT EXISTS llm_slots (
              slot_no INTEGER PRIMARY KEY,
              holder_id TEXT,
              expires_at TEXT
            );

            CREATE TABLE IF NOT EXISTS llm_usage_daily (
              day TEXT PRIMARY KEY,
              analyses_started INTEGER NOT NULL DEFAULT 0,
              analyses_completed INTEGER NOT NULL DEFAULT 0,
              model_calls INTEGER NOT NULL DEFAULT 0,
              prompt_tokens INTEGER NOT NULL DEFAULT 0,
              completion_tokens INTEGER NOT NULL DEFAULT 0,
              updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS guest_trials (
              device_hash TEXT PRIMARY KEY,
              ip_hash TEXT,
              created_at TEXT NOT NULL,
              completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS audit_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id TEXT,
              kind TEXT NOT NULL,
              ip_hash TEXT,
              meta TEXT,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        # Seed the fixed 20 trial seats + trial config + default LLM slots.
        for seat_no in range(1, 21):
            conn.execute(
                "INSERT OR IGNORE INTO trial_seats(seat_no) VALUES(?)", (seat_no,)
            )
        conn.execute("INSERT OR IGNORE INTO trial_config(id, signup_open) VALUES(1, 0)")
        try:
            slot_count = max(1, int(os.getenv("ITALK_LLM_CONCURRENCY", "2")))
        except ValueError:
            slot_count = 2
        for slot_no in range(1, slot_count + 1):
            conn.execute(
                "INSERT OR IGNORE INTO llm_slots(slot_no) VALUES(?)", (slot_no,)
            )

        # Safe idempotent migration for existing SQLite databases
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()
        }
        migrations: list[tuple[str, str]] = [
            ("amethysts", f"ALTER TABLE profiles ADD COLUMN amethysts INT DEFAULT {AMETHYST_START_GIFT}"),
            ("energy", f"ALTER TABLE profiles ADD COLUMN energy INT DEFAULT {ENERGY_MAX}"),
            ("energy_reset_date", "ALTER TABLE profiles ADD COLUMN energy_reset_date TEXT"),
            ("ability_reward_level", "ALTER TABLE profiles ADD COLUMN ability_reward_level INT DEFAULT 1"),
            ("streak_protected_date", "ALTER TABLE profiles ADD COLUMN streak_protected_date TEXT"),
            ("practice_language", "ALTER TABLE profiles ADD COLUMN practice_language TEXT DEFAULT 'zh'"),
            ("best_twister_3rep_s", "ALTER TABLE profiles ADD COLUMN best_twister_3rep_s REAL"),
        ]
        migrated_any = False
        for col_name, ddl in migrations:
            if col_name not in existing_cols:
                conn.execute(ddl)
                migrated_any = True

        today_str = date.today().isoformat()
        if migrated_any:
            rows = conn.execute(
                "SELECT id, xp_agility, xp_structure, xp_composure, amethysts, energy, energy_reset_date, ability_reward_level, streak_freeze_left, practice_language FROM profiles"
            ).fetchall()
            for r in rows:
                ab = compute_ability_metrics(r["xp_agility"], r["xp_structure"], r["xp_composure"])
                conn.execute(
                    """
                    UPDATE profiles
                    SET amethysts = COALESCE(amethysts, ?),
                        energy = COALESCE(energy, ?),
                        energy_reset_date = COALESCE(energy_reset_date, ?),
                        ability_reward_level = COALESCE(ability_reward_level, ?),
                        streak_freeze_left = MIN(?, MAX(0, COALESCE(streak_freeze_left, ?))),
                        practice_language = COALESCE(practice_language, 'zh')
                    WHERE id = ?
                    """,
                    (
                        AMETHYST_START_GIFT,
                        ENERGY_MAX,
                        today_str,
                        ab["ability_int"],
                        SHIELD_MAX,
                        SHIELD_START_GIFT,
                        r["id"],
                    ),
                )

        tc_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(trial_config)").fetchall()
        }
        if "asr_engine" not in tc_cols:
            conn.execute("ALTER TABLE trial_config ADD COLUMN asr_engine TEXT DEFAULT 'auto'")

        _ensure_profile(conn, DEFAULT_USER_ID)
        conn.commit()


def _reconcile_daily_state(
    conn: sqlite3.Connection,
    user_id: str,
    today: date | None = None,
) -> dict[str, Any]:
    """Ensure profile exists, refill daily 24:00 energy, and apply automatic streak-shield protection."""
    now_date = today or date.today()
    today_str = now_date.isoformat()
    _ensure_profile(conn, user_id, today=now_date)
    row = conn.execute("SELECT * FROM profiles WHERE id = ?", (user_id,)).fetchone()
    p = dict(row)

    updates: dict[str, Any] = {}

    # 1. Daily 24:00 automatic full energy refill (5/5)
    energy = int(p.get("energy") if p.get("energy") is not None else ENERGY_MAX)
    energy_reset_date = p.get("energy_reset_date")
    if energy_reset_date != today_str:
        energy = ENERGY_MAX
        updates["energy"] = energy
        updates["energy_reset_date"] = today_str
    elif energy < 0 or energy > ENERGY_MAX:
        energy = max(0, min(ENERGY_MAX, energy))
        updates["energy"] = energy

    # 2. Guard amethyst / shield / ability_reward_level defaults
    if p.get("amethysts") is None:
        updates["amethysts"] = AMETHYST_START_GIFT
    freeze_left = max(0, min(SHIELD_MAX, int(p.get("streak_freeze_left") or 0)))
    if freeze_left != p.get("streak_freeze_left"):
        updates["streak_freeze_left"] = freeze_left

    ab = compute_ability_metrics(
        p.get("xp_agility") or 0,
        p.get("xp_structure") or 0,
        p.get("xp_composure") or 0,
    )
    if p.get("ability_reward_level") is None:
        updates["ability_reward_level"] = ab["ability_int"]
    if p.get("practice_language") not in VALID_PRACTICE_LANGUAGES:
        updates["practice_language"] = "zh"

    # 3. Automatic Streak Shield protection for missed full days before today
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
                # Available shields protected earlier missed day(s), remaining unprotected day(s) broke the streak
                updates["streak_freeze_left"] = 0
                updates["current_streak"] = 0
                updates["streak_protected_date"] = None

    if updates:
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(
            f"UPDATE profiles SET {set_clause} WHERE id = ?",
            (*updates.values(), user_id),
        )
        p.update(updates)
    return p


def _apply_ability_amethyst_reward(
    conn: sqlite3.Connection,
    user_id: str,
) -> dict[str, Any]:
    """Award +5 amethysts each time the integer part of Impromptu Ability Score rises."""
    row = conn.execute(
        "SELECT xp_agility, xp_structure, xp_composure, amethysts, ability_reward_level FROM profiles WHERE id = ?",
        (user_id,),
    ).fetchone()
    if not row:
        return {"amethyst_gained": 0, "ability_level_up": False, "old_int": 1, "new_int": 1}

    ab = compute_ability_metrics(row["xp_agility"], row["xp_structure"], row["xp_composure"])
    old_int = max(1, int(row["ability_reward_level"] or 1))
    new_int = ab["ability_int"]
    if new_int > old_int:
        levels_up = new_int - old_int
        gained = levels_up * AMETHYST_LEVEL_UP_REWARD
        conn.execute(
            """
            UPDATE profiles
            SET amethysts = COALESCE(amethysts, 0) + ?,
                ability_reward_level = ?
            WHERE id = ?
            """,
            (gained, new_int, user_id),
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


def _enrich_profile(
    conn: sqlite3.Connection,
    profile: dict[str, Any],
    user_id: str,
    today: date | None = None,
) -> dict[str, Any]:
    today_str = (today or date.today()).isoformat()
    completed_today = (
        conn.execute(
            "SELECT COUNT(*) FROM practice_sessions WHERE user_id = ? AND session_date = ?",
            (user_id, today_str),
        ).fetchone()[0]
        > 0
    )
    ab = compute_ability_metrics(
        profile.get("xp_agility") or 0,
        profile.get("xp_structure") or 0,
        profile.get("xp_composure") or 0,
    )
    profile["completed_today"] = completed_today
    profile["amethysts"] = max(0, int(profile.get("amethysts") if profile.get("amethysts") is not None else AMETHYST_START_GIFT))
    profile["energy"] = max(0, min(ENERGY_MAX, int(profile.get("energy") if profile.get("energy") is not None else ENERGY_MAX)))
    profile["energy_max"] = ENERGY_MAX
    profile["practice_energy_cost"] = PRACTICE_ENERGY_COST
    profile["streak_freeze_left"] = max(0, min(SHIELD_MAX, int(profile.get("streak_freeze_left") or 0)))
    profile["streak_freeze_max"] = SHIELD_MAX
    profile["ability_score"] = ab["ability_score"]
    profile["ability_int"] = ab["ability_int"]
    profile["next_ability_int"] = ab["next_ability_int"]
    profile["ability_progress"] = ab["ability_progress"]
    lang_val = profile.get("practice_language")
    profile["practice_language"] = lang_val if lang_val in VALID_PRACTICE_LANGUAGES else "zh"
    profile["levels"] = {
        "agility": _xp_to_level(profile["xp_agility"]),
        "structure": _xp_to_level(profile["xp_structure"]),
        "composure": _xp_to_level(profile["xp_composure"]),
    }
    return profile


def get_profile(
    user_id: str = DEFAULT_USER_ID,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.get_profile(user_id, today=today)
    init_db()
    with get_conn() as conn:
        profile = _reconcile_daily_state(conn, user_id, today=today)
        conn.commit()
        return _enrich_profile(conn, profile, user_id, today=today)


def update_user_settings(
    user_id: str = DEFAULT_USER_ID,
    *,
    practice_language: str | None = None,
) -> dict[str, Any]:
    """Update persisted user preferences (currently practice_language: zh | random | en)."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.update_user_settings(user_id, practice_language=practice_language)
    init_db()
    if practice_language is not None:
        norm = str(practice_language).strip().lower()
        if norm not in VALID_PRACTICE_LANGUAGES:
            raise ValueError(f"不支持的练习语言选项：{practice_language}")
        with get_conn() as conn:
            _reconcile_daily_state(conn, user_id)
            conn.execute(
                "UPDATE profiles SET practice_language = ? WHERE id = ?",
                (norm, user_id),
            )
            conn.commit()
    return get_profile(user_id)


def list_shop_items(
    user_id: str = DEFAULT_USER_ID,
    *,
    profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    p = profile if profile is not None else get_profile(user_id)
    energy = int(p.get("energy", ENERGY_MAX))
    shields = int(p.get("streak_freeze_left", SHIELD_START_GIFT))
    return [
        {
            "key": "energy",
            "name": "能量值",
            "owned": energy,
            "max_owned": ENERGY_MAX,
            "price": ENERGY_PRICE_PER_POINT,
            "unit_label": "点",
            "can_buy": energy < ENERGY_MAX,
            "summary": "每次 3 分钟练习消耗 5 点，每天 24:00 自动充满",
            "detail": "可用紫水晶 1:1 购买补充能量值，上限 5/5。",
        },
        {
            "key": "streak_shield",
            "name": "免断签盾牌",
            "owned": shields,
            "max_owned": SHIELD_MAX,
            "price": SHIELD_PRICE,
            "unit_label": "个",
            "can_buy": shields < SHIELD_MAX,
            "summary": "遗漏打卡日自动免断签 1 天，守护连续记录",
            "detail": "开局赠送 1 个，最多同时持有 2 个，可用 5 紫水晶购买。",
        },
    ]


def consume_practice_energy(
    user_id: str = DEFAULT_USER_ID,
    *,
    cost: int = PRACTICE_ENERGY_COST,
    today: date | None = None,
) -> dict[str, Any]:
    """Atomically deduct energy when the user clicks Start on a 3-minute practice."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.consume_practice_energy(user_id, cost=cost, today=today)
    init_db()
    with get_conn() as conn:
        p = _reconcile_daily_state(conn, user_id, today=today)
        current_energy = int(p.get("energy") or 0)
        if current_energy < cost:
            conn.commit()
            raise ValueError(
                f"能量值不足（当前 {current_energy}/{ENERGY_MAX}），开始一次 3 分钟练习需消耗 {cost} 点能量。"
            )
        conn.execute(
            "UPDATE profiles SET energy = energy - ? WHERE id = ?",
            (cost, user_id),
        )
        conn.commit()
    updated_profile = get_profile(user_id, today=today)
    return {
        "started": True,
        "energy_spent": cost,
        "profile": updated_profile,
        "shop_items": list_shop_items(user_id, profile=updated_profile),
    }


def purchase_item(
    item_key: str,
    quantity: int = 1,
    *,
    user_id: str = DEFAULT_USER_ID,
    today: date | None = None,
) -> dict[str, Any]:
    """Purchase energy (1:1) or streak shield (5 amethysts, max 2) using amethysts."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.purchase_item(item_key, quantity, user_id=user_id, today=today)
    init_db()
    qty = int(quantity)
    if qty < 1:
        raise ValueError("购买数量必须大于 0。")

    with get_conn() as conn:
        p = _reconcile_daily_state(conn, user_id, today=today)
        amethysts = int(p.get("amethysts") or 0)

        if item_key == "energy":
            current_energy = int(p.get("energy") or 0)
            missing = ENERGY_MAX - current_energy
            if missing <= 0:
                conn.commit()
                raise ValueError(f"当前能量值已满（{ENERGY_MAX}/{ENERGY_MAX}），无需购买。")
            if qty > missing:
                conn.commit()
                raise ValueError(f"最多还可补充 {missing} 点能量值。")
            cost = qty * ENERGY_PRICE_PER_POINT
            if amethysts < cost:
                conn.commit()
                raise ValueError(f"紫水晶不足：需要 {cost} 枚，当前拥有 {amethysts} 枚。")
            conn.execute(
                "UPDATE profiles SET amethysts = amethysts - ?, energy = energy + ? WHERE id = ?",
                (cost, qty, user_id),
            )
        elif item_key == "streak_shield":
            current_shields = int(p.get("streak_freeze_left") or 0)
            missing = SHIELD_MAX - current_shields
            if missing <= 0:
                conn.commit()
                raise ValueError(f"免断签盾牌已达持有上限（{SHIELD_MAX}/{SHIELD_MAX}）。")
            if qty > missing:
                conn.commit()
                raise ValueError(f"最多还可购买 {missing} 个免断签盾牌。")
            cost = qty * SHIELD_PRICE
            if amethysts < cost:
                conn.commit()
                raise ValueError(f"紫水晶不足：需要 {cost} 枚，当前拥有 {amethysts} 枚。")
            conn.execute(
                "UPDATE profiles SET amethysts = amethysts - ?, streak_freeze_left = streak_freeze_left + ? WHERE id = ?",
                (cost, qty, user_id),
            )
        else:
            conn.commit()
            raise ValueError(f"未知道具类型：{item_key}")

        conn.commit()

    updated_profile = get_profile(user_id, today=today)
    return {
        "purchased": True,
        "item_key": item_key,
        "quantity": qty,
        "cost": cost,
        "profile": updated_profile,
        "shop_items": list_shop_items(user_id, profile=updated_profile),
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
    """Sandbox helper for Test Mode to quickly inspect energy, amethyst, shield, and ability level-up states."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.tune_profile_economy(
            user_id=user_id,
            energy=energy,
            amethysts=amethysts,
            amethysts_delta=amethysts_delta,
            streak_freeze_left=streak_freeze_left,
            xp_delta=xp_delta,
        )
    init_db()
    amethyst_reward: dict[str, Any] = {"amethyst_gained": 0, "ability_level_up": False}
    with get_conn() as conn:
        p = _reconcile_daily_state(conn, user_id)
        updates: dict[str, Any] = {}
        if energy is not None:
            updates["energy"] = max(0, min(ENERGY_MAX, int(energy)))
            updates["energy_reset_date"] = date.today().isoformat()
        if amethysts is not None:
            updates["amethysts"] = max(0, int(amethysts))
        elif amethysts_delta is not None:
            cur_am = int(p.get("amethysts") if p.get("amethysts") is not None else AMETHYST_START_GIFT)
            updates["amethysts"] = max(0, cur_am + int(amethysts_delta))
        if streak_freeze_left is not None:
            updates["streak_freeze_left"] = max(0, min(SHIELD_MAX, int(streak_freeze_left)))
        if xp_delta is not None and int(xp_delta) != 0:
            delta_each = int(xp_delta)
            updates["xp_agility"] = max(0, int(p.get("xp_agility") or 0) + delta_each)
            updates["xp_structure"] = max(0, int(p.get("xp_structure") or 0) + delta_each)
            updates["xp_composure"] = max(0, int(p.get("xp_composure") or 0) + delta_each)
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE profiles SET {set_clause} WHERE id = ?",
                (*updates.values(), user_id),
            )
            if xp_delta is not None and int(xp_delta) > 0:
                amethyst_reward = _apply_ability_amethyst_reward(conn, user_id)
            conn.commit()
    return {
        "profile": get_profile(user_id),
        "amethyst_reward": amethyst_reward,
    }


def _xp_to_level(xp: int) -> dict[str, Any]:
    level = max(1, xp // 100 + 1)
    in_level = xp % 100
    return {"level": level, "xp": xp, "progress": round(in_level / 100.0, 2)}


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
    user_id: str = DEFAULT_USER_ID,
) -> dict[str, Any]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.save_practice_session(
            practice_type=practice_type,
            prompt_payload=prompt_payload,
            transcript_segments=transcript_segments,
            acoustic_summary=acoustic_summary,
            ai_feedback=ai_feedback,
            highlight_clip_url=highlight_clip_url,
            improve_clip_url=improve_clip_url,
            warmup_type=warmup_type,
            warmup_metrics=warmup_metrics,
            user_id=user_id,
        )
    session_id = str(uuid.uuid4())
    today = date.today()
    today_str = today.isoformat()

    scores = ai_feedback.get("scores", {})
    fluency = int(scores.get("fluency", 70))
    structure = int(scores.get("structure", 70))
    presence = int(scores.get("presence", 70))
    vocal = int(scores.get("vocal_energy", 70))

    # Compute XP gains mapped to the 3 ability radar dimensions
    agility_gain = max(8, round((fluency + vocal) / 10))
    if practice_type in ("M06", "M10"):
        agility_gain += 6
    structure_gain = max(8, round(structure / 5))
    if practice_type == "M07":
        structure_gain += 6
    composure_gain = max(8, round((presence + fluency) / 10))
    if practice_type in ("M09", "M19"):
        composure_gain += 6

    init_db()
    with get_conn() as conn:
        p = _reconcile_daily_state(conn, user_id, today=today)
        conn.execute(
            """
            INSERT INTO practice_sessions (
              id, user_id, session_date, warmup_type, warmup_metrics,
              practice_type, prompt_payload, transcript_segments, acoustic_summary,
              ai_feedback, highlight_clip_url, improve_clip_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                user_id,
                today_str,
                warmup_type,
                json.dumps(warmup_metrics, ensure_ascii=False) if warmup_metrics else None,
                practice_type,
                json.dumps(prompt_payload, ensure_ascii=False),
                json.dumps(transcript_segments, ensure_ascii=False),
                json.dumps(acoustic_summary, ensure_ascii=False),
                json.dumps(ai_feedback, ensure_ascii=False),
                highlight_clip_url,
                improve_clip_url,
            ),
        )

        last_date_str = p.get("last_practice_date")
        protected_date_str = p.get("streak_protected_date")
        streak = int(p.get("current_streak") or 0)
        longest = int(p.get("longest_streak") or 0)
        freeze_left = int(p.get("streak_freeze_left") or 0)

        if last_date_str == today_str:
            pass
        elif streak > 0 and last_date_str is not None:
            anchor_str = (
                max(last_date_str, protected_date_str)
                if protected_date_str
                else last_date_str
            )
            delta = (today - date.fromisoformat(anchor_str)).days
            if delta == 1:
                streak += 1
            else:
                streak = 1
        else:
            streak = 1

        longest = max(longest, streak)
        quota_used = int(p.get("daily_quota_used") or 0)
        if p.get("quota_reset_date") != today_str:
            quota_used = 1
        else:
            quota_used += 1

        conn.execute(
            """
            UPDATE profiles
            SET current_streak = ?,
                longest_streak = ?,
                streak_freeze_left = ?,
                streak_protected_date = NULL,
                xp_agility = xp_agility + ?,
                xp_structure = xp_structure + ?,
                xp_composure = xp_composure + ?,
                last_practice_date = ?,
                daily_quota_used = ?,
                quota_reset_date = ?
            WHERE id = ?
            """,
            (
                streak,
                longest,
                freeze_left,
                agility_gain,
                structure_gain,
                composure_gain,
                today_str,
                quota_used,
                today_str,
                user_id,
            ),
        )
        amethyst_reward = _apply_ability_amethyst_reward(conn, user_id)
        conn.commit()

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
    """Save the micro-reflection (optionally scoped to its owner via user_id)."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.save_reflection(session_id, reflection_good, reflection_next_focus, user_id=user_id)
    with get_conn() as conn:
        sql = """
            UPDATE practice_sessions
            SET reflection_good = ?, reflection_next_focus = ?
            WHERE id = ?
        """
        params: list[Any] = [reflection_good.strip(), reflection_next_focus.strip(), session_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        cur = conn.execute(sql, tuple(params))
        conn.commit()
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM practice_sessions WHERE id = ?" + (" AND user_id = ?" if user_id is not None else ""),
            (session_id, user_id) if user_id is not None else (session_id,),
        ).fetchone()
        return _deserialize_session(dict(row))


def update_session_summary_title(session_id: str, summary_title: str) -> bool:
    """Persist an AI-summarized short title into a session's ai_feedback JSON."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.update_session_summary_title(session_id, summary_title)
    clean = (summary_title or "").strip()
    if not clean:
        return False
    with get_conn() as conn:
        row = conn.execute(
            "SELECT ai_feedback FROM practice_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return False
        try:
            fb = json.loads(row["ai_feedback"]) if isinstance(row["ai_feedback"], str) else dict(row["ai_feedback"] or {})
        except (TypeError, json.JSONDecodeError):
            fb = {}
        fb["summary_title"] = clean
        conn.execute(
            "UPDATE practice_sessions SET ai_feedback = ? WHERE id = ?",
            (json.dumps(fb, ensure_ascii=False), session_id),
        )
        conn.commit()
        return True


def list_recent_sessions(
    limit: int = 14,
    user_id: str = DEFAULT_USER_ID,
) -> list[dict[str, Any]]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.list_recent_sessions(limit=limit, user_id=user_id)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM practice_sessions
            WHERE user_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [_deserialize_session(dict(r)) for r in rows]


def get_week_sessions(user_id: str = DEFAULT_USER_ID) -> tuple[str, list[dict[str, Any]]]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.get_week_sessions(user_id=user_id)
    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    week_start_str = week_start.isoformat()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM practice_sessions
            WHERE user_id = ? AND session_date >= ?
            ORDER BY created_at ASC
            """,
            (user_id, week_start_str),
        ).fetchall()
        return week_start_str, [_deserialize_session(dict(r)) for r in rows]


def get_cached_weekly_report(week_start: str, user_id: str = DEFAULT_USER_ID) -> dict[str, Any] | None:
    if is_pg_backend():
        from . import pg_db

        return pg_db.get_cached_weekly_report(week_start, user_id=user_id)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM weekly_reports WHERE user_id = ? AND week_start = ?",
            (user_id, week_start),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["summary_metrics"] = json.loads(d["summary_metrics"])
        d["highlight_compare"] = json.loads(d["highlight_compare"])
        return d


def upsert_weekly_report(
    *,
    week_start: str,
    summary_metrics: dict[str, Any],
    highlight_compare: dict[str, Any],
    ai_weekly_advice: str,
    user_id: str = DEFAULT_USER_ID,
) -> dict[str, Any]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.upsert_weekly_report(
            week_start=week_start,
            summary_metrics=summary_metrics,
            highlight_compare=highlight_compare,
            ai_weekly_advice=ai_weekly_advice,
            user_id=user_id,
        )
    report_id = str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO weekly_reports (id, user_id, week_start, summary_metrics, highlight_compare, ai_weekly_advice)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, week_start) DO UPDATE SET
              summary_metrics = excluded.summary_metrics,
              highlight_compare = excluded.highlight_compare,
              ai_weekly_advice = excluded.ai_weekly_advice,
              created_at = CURRENT_TIMESTAMP
            """,
            (
                report_id,
                user_id,
                week_start,
                json.dumps(summary_metrics, ensure_ascii=False),
                json.dumps(highlight_compare, ensure_ascii=False),
                ai_weekly_advice,
            ),
        )
        conn.commit()
    return {
        "week_start": week_start,
        "summary_metrics": summary_metrics,
        "highlight_compare": highlight_compare,
        "ai_weekly_advice": ai_weekly_advice,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def _deserialize_session(row: dict[str, Any]) -> dict[str, Any]:
    for key in ("warmup_metrics", "prompt_payload", "transcript_segments", "acoustic_summary", "ai_feedback"):
        if isinstance(row.get(key), str) and row[key]:
            try:
                row[key] = json.loads(row[key])
            except json.JSONDecodeError:
                pass
    return row


def get_daily_combo_override(
    combo_date: str | None = None,
    user_id: str = DEFAULT_USER_ID,
) -> dict[str, Any] | None:
    if is_pg_backend():
        from . import pg_db

        return pg_db.get_daily_combo_override(combo_date, user_id=user_id)
    d_str = combo_date or date.today().isoformat()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM daily_combo_overrides WHERE user_id = ? AND combo_date = ?",
            (user_id, d_str),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["combo"] = json.loads(d["combo_json"])
        return d


def save_daily_combo_override(
    *,
    combo_date: str,
    warmup_code: str,
    practice_code: str,
    combo: dict[str, Any],
    user_id: str = DEFAULT_USER_ID,
) -> dict[str, Any]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.save_daily_combo_override(
            combo_date=combo_date,
            warmup_code=warmup_code,
            practice_code=practice_code,
            combo=combo,
            user_id=user_id,
        )
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT reroll_count FROM daily_combo_overrides WHERE user_id = ? AND combo_date = ?",
            (user_id, combo_date),
        ).fetchone()
        next_count = int(existing["reroll_count"]) + 1 if existing else 1
        conn.execute(
            """
            INSERT INTO daily_combo_overrides (user_id, combo_date, warmup_code, practice_code, reroll_count, combo_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, combo_date) DO UPDATE SET
              warmup_code = excluded.warmup_code,
              practice_code = excluded.practice_code,
              reroll_count = excluded.reroll_count,
              combo_json = excluded.combo_json,
              created_at = CURRENT_TIMESTAMP
            """,
            (
                user_id,
                combo_date,
                warmup_code,
                practice_code,
                next_count,
                json.dumps(combo, ensure_ascii=False),
            ),
        )
        conn.commit()
    return {"reroll_count": next_count, "combo": combo}


def set_daily_combo_override(
    *,
    combo_date: str,
    warmup_code: str,
    practice_code: str,
    combo: dict[str, Any],
    reroll_count: int = 0,
    user_id: str = DEFAULT_USER_ID,
) -> dict[str, Any]:
    """Explicitly set a daily combo override (used by Test Mode without burning reroll quota)."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.set_daily_combo_override(
            combo_date=combo_date,
            warmup_code=warmup_code,
            practice_code=practice_code,
            combo=combo,
            reroll_count=reroll_count,
            user_id=user_id,
        )
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO daily_combo_overrides (user_id, combo_date, warmup_code, practice_code, reroll_count, combo_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, combo_date) DO UPDATE SET
              warmup_code = excluded.warmup_code,
              practice_code = excluded.practice_code,
              reroll_count = excluded.reroll_count,
              combo_json = excluded.combo_json,
              created_at = CURRENT_TIMESTAMP
            """,
            (
                user_id,
                combo_date,
                warmup_code,
                practice_code,
                max(0, int(reroll_count)),
                json.dumps(combo, ensure_ascii=False),
            ),
        )
        conn.commit()
    return {"reroll_count": max(0, int(reroll_count)), "combo": combo}


def reset_daily_reroll(
    combo_date: str | None = None,
    user_id: str = DEFAULT_USER_ID,
) -> None:
    """Clear today's daily combo override so the user can test daily reroll again."""
    if is_pg_backend():
        from . import pg_db

        pg_db.reset_daily_reroll(combo_date, user_id=user_id)
        return
    init_db()
    d_str = combo_date or date.today().isoformat()
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM daily_combo_overrides WHERE user_id = ? AND combo_date = ?",
            (user_id, d_str),
        )
        conn.commit()


def get_user_stats_summary(user_id: str = DEFAULT_USER_ID) -> dict[str, Any]:
    """Return compact state metrics for the Test Mode workbench."""
    profile = get_profile(user_id)
    today_str = date.today().isoformat()
    override = get_daily_combo_override(today_str, user_id=user_id)
    reroll_remaining = max(0, 1 - int(override.get("reroll_count") or 0)) if override else 1
    if is_pg_backend():
        from . import pg_db

        total_sessions = pg_db.count_user_sessions(user_id)
    else:
        with get_conn() as conn:
            total_sessions = conn.execute(
                "SELECT COUNT(*) FROM practice_sessions WHERE user_id = ?",
                (user_id,),
            ).fetchone()[0]
    achievements = list_achievements(user_id)
    unlocked_count = sum(1 for a in achievements if a.get("unlocked"))
    return {
        "user_id": user_id,
        "is_sandbox": user_id == TEST_SANDBOX_USER_ID,
        "profile": profile,
        "total_sessions": total_sessions,
        "reroll_remaining": reroll_remaining,
        "unlocked_achievements": unlocked_count,
        "total_achievements": len(achievements),
    }


def reset_local_data(
    user_id: str = DEFAULT_USER_ID,
    *,
    clear_timings: bool | None = None,
) -> dict[str, Any]:
    """Clear practice sessions, weekly reports, overrides, achievements, clips, and reset XP/streak for user_id."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.reset_local_data(user_id=user_id, clear_timings=clear_timings)
    init_db()
    should_clear_timings = (user_id == DEFAULT_USER_ID) if clear_timings is None else bool(clear_timings)
    clip_names_to_remove: set[str] = set()
    other_clip_names: set[str] = set()

    with get_conn() as conn:
        _ensure_profile(conn, user_id)
        for row in conn.execute(
            "SELECT highlight_clip_url, improve_clip_url FROM practice_sessions WHERE user_id = ?",
            (user_id,),
        ).fetchall():
            for col in ("highlight_clip_url", "improve_clip_url"):
                url = row[col]
                if url:
                    clip_names_to_remove.add(Path(url).name)
        for row in conn.execute(
            "SELECT highlight_clip_url, improve_clip_url FROM practice_sessions WHERE user_id != ?",
            (user_id,),
        ).fetchall():
            for col in ("highlight_clip_url", "improve_clip_url"):
                url = row[col]
                if url:
                    other_clip_names.add(Path(url).name)

        conn.execute("DELETE FROM practice_sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM weekly_reports WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM daily_combo_overrides WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM user_achievements WHERE user_id = ?", (user_id,))
        if should_clear_timings:
            conn.execute("DELETE FROM analysis_timings")
        today_iso = date.today().isoformat()
        conn.execute(
            """
            UPDATE profiles
            SET current_streak = 0,
                longest_streak = 0,
                streak_freeze_left = ?,
                streak_protected_date = NULL,
                xp_agility = 0,
                xp_structure = 0,
                xp_composure = 0,
                last_practice_date = NULL,
                daily_quota_used = 0,
                quota_reset_date = ?,
                amethysts = ?,
                energy = ?,
                energy_reset_date = ?,
                ability_reward_level = 1,
                practice_language = 'zh',
                best_twister_3rep_s = NULL
            WHERE id = ?
            """,
            (
                SHIELD_START_GIFT,
                today_iso,
                AMETHYST_START_GIFT,
                ENERGY_MAX,
                today_iso,
                user_id,
            ),
        )
        conn.commit()
    ensure_dirs()
    for clip_name in clip_names_to_remove - other_clip_names:
        clip_path = CLIPS_DIR / clip_name
        if clip_path.is_file():
            try:
                clip_path.unlink()
            except OSError:
                pass
    return get_profile(user_id)


# =========================================================================
# WARM-UP XP & DUOLINGO-STYLE 28-ACHIEVEMENT TREE (5 BRANCHES · 28 NODES)
# =========================================================================

ACHIEVEMENT_BRANCHES: list[dict[str, str]] = [
    {
        "key": "streak",
        "title": "习惯连胜",
        "subtitle": "每天三分钟，把表达炼成肌肉记忆",
        "icon": "flame",
    },
    {
        "key": "fluency",
        "title": "气场流畅",
        "subtitle": "戒除自我贬低，用停顿取代口头禅",
        "icon": "shield",
    },
    {
        "key": "mastery",
        "title": "巅峰表现",
        "subtitle": "结论先行，追求结构与气场的高光输出",
        "icon": "trophy",
    },
    {
        "key": "arena",
        "title": "实战图鉴",
        "subtitle": "解锁全题型、绕口令竞速与高压控场，双语游刃有余",
        "icon": "layers",
    },
    {
        "key": "growth",
        "title": "自省精进",
        "subtitle": "坚持微自省与长期沉淀，完成表达重塑",
        "icon": "sparkles",
    },
]

TIER_TONE_MAP: dict[int, str] = {
    1: "sage",      # T1 入门 -> 绿
    2: "slate",     # T2 进阶 -> 蓝
    3: "ochre",     # T3 精通 -> 金
    4: "amethyst",  # T4 传奇 -> 紫
}

ACHIEVEMENT_CATALOG: list[dict[str, Any]] = [
    # --- Branch 1: 习惯连胜 (Habit & Streak · 5) ---
    {
        "key": "first_loop",
        "branch": "streak",
        "branch_label": "习惯连胜",
        "tier": 1,
        "prereq": None,
        "title": "初次开口",
        "desc": "完成首次 3 分钟即兴表达闭环",
        "icon": "sparkles",
        "tone": "sage",
        "badge_tag": None,
        "target": 1,
        "unit": "场",
    },
    {
        "key": "streak_3",
        "branch": "streak",
        "branch_label": "习惯连胜",
        "tier": 2,
        "prereq": "first_loop",
        "title": "三日连胜",
        "desc": "连续 3 天完成每日 3 分钟打卡",
        "icon": "flame",
        "tone": "slate",
        "badge_tag": "3",
        "target": 3,
        "unit": "天",
    },
    {
        "key": "streak_7",
        "branch": "streak",
        "branch_label": "习惯连胜",
        "tier": 3,
        "prereq": "streak_3",
        "title": "七日习惯养成",
        "desc": "连续 7 天完成每日 3 分钟打卡",
        "icon": "flame",
        "tone": "ochre",
        "badge_tag": "7",
        "target": 7,
        "unit": "天",
    },
    {
        "key": "streak_14",
        "branch": "streak",
        "branch_label": "习惯连胜",
        "tier": 3,
        "prereq": "streak_7",
        "title": "双周铁人",
        "desc": "连续 14 天完成每日 3 分钟打卡",
        "icon": "flame",
        "tone": "ochre",
        "badge_tag": "14",
        "target": 14,
        "unit": "天",
    },
    {
        "key": "streak_30",
        "branch": "streak",
        "branch_label": "习惯连胜",
        "tier": 4,
        "prereq": "streak_14",
        "title": "月度常青",
        "desc": "连续 30 天完成每日 3 分钟打卡",
        "icon": "trophy",
        "tone": "amethyst",
        "badge_tag": "30",
        "target": 30,
        "unit": "天",
    },
    # --- Branch 2: 气场流畅 (Presence & Fluency · 5) ---
    {
        "key": "zero_apology",
        "branch": "fluency",
        "branch_label": "气场流畅",
        "tier": 1,
        "prereq": None,
        "title": "气场全开",
        "desc": "单场实战零「预先道歉」红牌",
        "icon": "shield",
        "tone": "sage",
        "badge_tag": None,
        "target": 1,
        "unit": "场",
    },
    {
        "key": "zero_apology_5",
        "branch": "fluency",
        "branch_label": "气场流畅",
        "tier": 2,
        "prereq": "zero_apology",
        "title": "笃定开场",
        "desc": "累计 5 场实战零「预先道歉」红牌",
        "icon": "shield",
        "tone": "slate",
        "badge_tag": "5",
        "target": 5,
        "unit": "场",
    },
    {
        "key": "zero_filler",
        "branch": "fluency",
        "branch_label": "气场流畅",
        "tier": 2,
        "prereq": "zero_apology",
        "title": "纯净表达",
        "desc": "单场实战口语填充词为 0 次",
        "icon": "wind",
        "tone": "slate",
        "badge_tag": "0",
        "target": 1,
        "unit": "场",
    },
    {
        "key": "breath_master",
        "branch": "fluency",
        "branch_label": "气场流畅",
        "tier": 3,
        "prereq": "zero_filler",
        "title": "呼吸节拍师",
        "desc": "累计 5 场达成自然句间停顿节奏",
        "icon": "wind",
        "tone": "ochre",
        "badge_tag": "5",
        "target": 5,
        "unit": "场",
    },
    {
        "key": "vocal_charm",
        "branch": "fluency",
        "branch_label": "气场流畅",
        "tier": 3,
        "prereq": "breath_master",
        "title": "声音感染力",
        "desc": "单场声音活力 ≥ 90 分且语调有起伏",
        "icon": "activity",
        "tone": "ochre",
        "badge_tag": "90+",
        "target": 1,
        "unit": "场",
    },
    # --- Branch 3: 巅峰表现 (Structure & Mastery · 5) ---
    {
        "key": "bluf_ace",
        "branch": "mastery",
        "branch_label": "巅峰表现",
        "tier": 1,
        "prereq": None,
        "title": "结论先行",
        "desc": "单场前 10 秒直接切题且结构分 ≥ 80",
        "icon": "target",
        "tone": "sage",
        "badge_tag": None,
        "target": 1,
        "unit": "场",
    },
    {
        "key": "high_score_85",
        "branch": "mastery",
        "branch_label": "巅峰表现",
        "tier": 2,
        "prereq": "bluf_ace",
        "title": "高光时刻",
        "desc": "单场实战四维均分达到 85 分以上",
        "icon": "activity",
        "tone": "slate",
        "badge_tag": "85",
        "target": 85,
        "unit": "分",
    },
    {
        "key": "high_score_90",
        "branch": "mastery",
        "branch_label": "巅峰表现",
        "tier": 3,
        "prereq": "high_score_85",
        "title": "卓越表达",
        "desc": "单场实战四维均分达到 90 分以上",
        "icon": "trophy",
        "tone": "ochre",
        "badge_tag": "90",
        "target": 90,
        "unit": "分",
    },
    {
        "key": "perfect_quad",
        "branch": "mastery",
        "branch_label": "巅峰表现",
        "tier": 4,
        "prereq": "high_score_90",
        "title": "全能四维",
        "desc": "单场流畅、结构、气场、活力全部 ≥ 85 分",
        "icon": "trophy",
        "tone": "amethyst",
        "badge_tag": None,
        "target": 1,
        "unit": "场",
    },
    {
        "key": "ability_lv2",
        "branch": "mastery",
        "branch_label": "巅峰表现",
        "tier": 2,
        "prereq": "high_score_85",
        "title": "初阶跃升",
        "desc": "即席能力值首次跃升至 2.0",
        "icon": "bolt",
        "tone": "slate",
        "badge_tag": "2.0",
        "target": 2.0,
        "unit": "级",
    },
    # --- Branch 4: 实战图鉴 (Arena, Speed-Run & Exploration · 8) ---
    {
        "key": "warmup_all",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 2,
        "prereq": None,
        "title": "热身全能",
        "desc": "集齐全部 3 种 30 秒破冰热身训练",
        "icon": "mouth",
        "tone": "slate",
        "badge_tag": "3",
        "target": 3,
        "unit": "种",
    },
    {
        "key": "practice_all",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 3,
        "prereq": "warmup_all",
        "title": "实战全图鉴",
        "desc": "集齐全部 5 种 90 秒即兴实战科目",
        "icon": "layers",
        "tone": "ochre",
        "badge_tag": "5",
        "target": 5,
        "unit": "种",
    },
    {
        "key": "twist_ace",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 2,
        "prereq": None,
        "title": "临危不乱",
        "desc": "成功通过「突发词无缝接入」实战",
        "icon": "bolt",
        "tone": "slate",
        "badge_tag": None,
        "target": 1,
        "unit": "场",
    },
    {
        "key": "reclaim_ace",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 3,
        "prereq": "twist_ace",
        "title": "控场大师",
        "desc": "成功接住「AI 打断控场对练」实战",
        "icon": "messageAlert",
        "tone": "ochre",
        "badge_tag": None,
        "target": 1,
        "unit": "场",
    },
    {
        "key": "bilingual_speaker",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 3,
        "prereq": "practice_all",
        "title": "双语即席",
        "desc": "分别完成中文与英文 90 秒即兴实战",
        "icon": "cube",
        "tone": "ochre",
        "badge_tag": "中/EN",
        "target": 2,
        "unit": "语",
    },
    {
        "key": "twister_adept",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 2,
        "prereq": "warmup_all",
        "title": "绕口令能手",
        "desc": "10 秒内念完 3 遍绕口令，且准确率 ≥ 99%",
        "icon": "mouth",
        "tone": "slate",
        "badge_tag": "10s",
        "comparison": "lte",
        "target": 10.0,
        "unit": "秒",
    },
    {
        "key": "twister_pro",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 3,
        "prereq": "twister_adept",
        "title": "绕口令高手",
        "desc": "7 秒内念完 3 遍绕口令，且准确率 ≥ 99%",
        "icon": "mouth",
        "tone": "ochre",
        "badge_tag": "7s",
        "comparison": "lte",
        "target": 7.0,
        "unit": "秒",
    },
    {
        "key": "twister_master",
        "branch": "arena",
        "branch_label": "实战图鉴",
        "tier": 4,
        "prereq": "twister_pro",
        "title": "绕口令大师",
        "desc": "5 秒内念完 3 遍绕口令，且准确率 ≥ 99%",
        "icon": "trophy",
        "tone": "amethyst",
        "badge_tag": "5s",
        "comparison": "lte",
        "target": 5.0,
        "unit": "秒",
    },
    # --- Branch 5: 自省精进 (Reflection & Milestones · 5) ---
    {
        "key": "sessions_5",
        "branch": "growth",
        "branch_label": "自省精进",
        "tier": 1,
        "prereq": None,
        "title": "渐入佳境",
        "desc": "累计完成 5 场完整 3 分钟即兴闭环",
        "icon": "sparkles",
        "tone": "sage",
        "badge_tag": "5",
        "target": 5,
        "unit": "场",
    },
    {
        "key": "sessions_20",
        "branch": "growth",
        "branch_label": "自省精进",
        "tier": 2,
        "prereq": "sessions_5",
        "title": "开口达人",
        "desc": "累计完成 20 场完整 3 分钟即兴闭环",
        "icon": "heart",
        "tone": "slate",
        "badge_tag": "20",
        "target": 20,
        "unit": "场",
    },
    {
        "key": "sessions_50",
        "branch": "growth",
        "branch_label": "自省精进",
        "tier": 4,
        "prereq": "sessions_20",
        "title": "百炼成钢",
        "desc": "累计完成 50 场完整 3 分钟即兴闭环",
        "icon": "trophy",
        "tone": "amethyst",
        "badge_tag": "50",
        "target": 50,
        "unit": "场",
    },
    {
        "key": "reflect_10",
        "branch": "growth",
        "branch_label": "自省精进",
        "tier": 2,
        "prereq": "sessions_5",
        "title": "元认知觉察",
        "desc": "累计保存 10 条练习微自省记录",
        "icon": "pen",
        "tone": "slate",
        "badge_tag": "10",
        "target": 10,
        "unit": "条",
    },
    {
        "key": "ability_lv5",
        "branch": "growth",
        "branch_label": "自省精进",
        "tier": 4,
        "prereq": "ability_lv2",
        "title": "即席宗师",
        "desc": "即席能力值达到 5.0 里程碑",
        "icon": "trophy",
        "tone": "amethyst",
        "badge_tag": "5.0",
        "target": 5.0,
        "unit": "级",
    },
]


def record_twister_3rep_best(
    completion_s: float,
    *,
    user_id: str = DEFAULT_USER_ID,
) -> float | None:
    """Persist fastest verified 3-rep >=99% M02 tongue-twister completion time (seconds)."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.record_twister_3rep_best(completion_s, user_id=user_id)
    val = round(float(completion_s), 2)
    if val <= 0:
        return None
    init_db()
    with get_conn() as conn:
        p = _reconcile_daily_state(conn, user_id)
        existing = p.get("best_twister_3rep_s")
        best = val if existing is None or float(existing) <= 0 else min(float(existing), val)
        conn.execute(
            "UPDATE profiles SET best_twister_3rep_s = ? WHERE id = ?",
            (round(best, 2), user_id),
        )
        conn.commit()
    return round(best, 2)


def _compute_achievement_stats(
    conn: sqlite3.Connection,
    user_id: str,
    profile: dict[str, Any],
) -> dict[str, Any]:
    """Aggregate all historical & profile facts needed to score and track all 28 achievements."""
    rows = conn.execute(
        """
        SELECT warmup_type, warmup_metrics, practice_type, acoustic_summary, ai_feedback,
               reflection_good, reflection_next_focus
        FROM practice_sessions
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchall()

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
        w_type = (r["warmup_type"] or "").upper()
        if w_type in ("M01", "M24", "M02"):
            distinct_warmups.add(w_type)
        p_type = (r["practice_type"] or "").upper()
        if p_type in ("M06", "M07", "M09", "M10", "M19"):
            distinct_practices.add(p_type)

        if w_type == "M02" and r["warmup_metrics"]:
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
            ac = json.loads(r["acoustic_summary"] or "{}") if isinstance(r["acoustic_summary"], str) else (r["acoustic_summary"] or {})
        except json.JSONDecodeError:
            ac = {}
        try:
            fb = json.loads(r["ai_feedback"] or "{}") if isinstance(r["ai_feedback"], str) else (r["ai_feedback"] or {})
        except json.JSONDecodeError:
            fb = {}

        alert = fb.get("pre_apology_alert") or {}
        if not alert.get("triggered"):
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
            avg_s = sum(vals) / 4.0
            if avg_s > max_avg_score:
                max_avg_score = avg_s
            if all(v >= 85 for v in vals):
                perfect_quad_sessions += 1

        if int(scores.get("vocal_energy") or 0) >= 90 and ac.get("pitch_variation_level") == "balanced":
            vocal_charm_sessions += 1

        struct = fb.get("structure_check") or {}
        if struct.get("bluf_first_10s") and int(scores.get("structure") or 0) >= 80:
            bluf_ace_sessions += 1

        special = fb.get("special_mode_check") or {}
        if p_type == "M10" and special.get("passed"):
            m10_passed += 1
        if p_type == "M19" and special.get("passed"):
            m19_passed += 1

        lang = (ac.get("language") or "").lower()
        if lang in ("zh", "en"):
            distinct_languages.add(lang)

        if (r["reflection_good"] or "").strip() or (r["reflection_next_focus"] or "").strip():
            reflections_count += 1

    best_streak = max(int(profile.get("current_streak") or 0), int(profile.get("longest_streak") or 0))
    ability_score = float(profile.get("ability_score") or 1.0)

    return {
        "total_sessions": total_sessions,
        "best_streak": best_streak,
        "zero_apology_sessions": zero_apology_sessions,
        "zero_filler_sessions": zero_filler_sessions,
        "good_pause_sessions": good_pause_sessions,
        "vocal_charm_sessions": vocal_charm_sessions,
        "bluf_ace_sessions": bluf_ace_sessions,
        "max_avg_score": max_avg_score,
        "perfect_quad_sessions": perfect_quad_sessions,
        "ability_score": ability_score,
        "distinct_warmups": len(distinct_warmups),
        "distinct_practices": len(distinct_practices),
        "m10_passed": m10_passed,
        "m19_passed": m19_passed,
        "distinct_languages": len(distinct_languages),
        "best_twister_3rep_s": round(best_twister_3rep_s, 2) if best_twister_3rep_s is not None else None,
        "reflections_count": reflections_count,
    }


def _evaluate_achievement_progress(
    key: str,
    stats: dict[str, Any],
    target: int | float,
) -> tuple[bool, int | float | None, int]:
    """Return (qualified, progress_current, progress_pct) for a given achievement key."""
    if key in ("twister_adept", "twister_pro", "twister_master"):
        best_s = stats.get("best_twister_3rep_s")
        if best_s is None or float(best_s) <= 0:
            return False, None, 0
        best_val = round(float(best_s), 2)
        if best_val <= float(target) + 1e-9:
            return True, best_val, 100
        pct = int(round(max(5.0, min(99.0, (float(target) / best_val) * 100.0))))
        return False, best_val, pct

    stat_map: dict[str, int | float] = {
        "first_loop": stats["total_sessions"],
        "streak_3": stats["best_streak"],
        "streak_7": stats["best_streak"],
        "streak_14": stats["best_streak"],
        "streak_30": stats["best_streak"],
        "zero_apology": stats["zero_apology_sessions"],
        "zero_apology_5": stats["zero_apology_sessions"],
        "zero_filler": stats["zero_filler_sessions"],
        "breath_master": stats["good_pause_sessions"],
        "vocal_charm": stats["vocal_charm_sessions"],
        "bluf_ace": stats["bluf_ace_sessions"],
        "high_score_85": stats["max_avg_score"],
        "high_score_90": stats["max_avg_score"],
        "perfect_quad": stats["perfect_quad_sessions"],
        "ability_lv2": stats["ability_score"],
        "warmup_all": stats["distinct_warmups"],
        "practice_all": stats["distinct_practices"],
        "twist_ace": stats["m10_passed"],
        "reclaim_ace": stats["m19_passed"],
        "bilingual_speaker": stats["distinct_languages"],
        "sessions_5": stats["total_sessions"],
        "sessions_20": stats["total_sessions"],
        "sessions_50": stats["total_sessions"],
        "reflect_10": stats["reflections_count"],
        "ability_lv5": stats["ability_score"],
    }
    raw = stat_map.get(key, 0)
    qualified = raw >= target

    if key in ("ability_lv2", "ability_lv5"):
        span = max(0.1, float(target) - 1.0)
        pct = int(round(max(0.0, min(1.0, (float(raw) - 1.0) / span)) * 100))
        cur: int | float = round(min(float(raw), float(target)), 1)
        return qualified, cur, pct

    if key in ("high_score_85", "high_score_90"):
        pct = int(round(max(0.0, min(1.0, float(raw) / float(target))) * 100))
        cur = min(int(round(float(raw))), int(target))
        return qualified, cur, pct

    pct = int(round(max(0.0, min(1.0, float(raw) / max(1.0, float(target)))) * 100))
    cur = min(int(raw), int(target))
    return qualified, cur, pct


def award_warmup_xp(
    warmup_type: str,
    score: int,
    user_id: str = DEFAULT_USER_ID,
) -> dict[str, Any]:
    """Grant immediate XP for completing a 30s warm-up."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.award_warmup_xp(warmup_type, score, user_id=user_id)
    gain = max(5, min(10, round(int(score) / 12)))
    is_composure = warmup_type.upper() == "M24"
    col = "xp_composure" if is_composure else "xp_agility"
    dim_key = "composure" if is_composure else "agility"
    dim_label = "控场稳健" if is_composure else "临场敏捷"

    init_db()
    with get_conn() as conn:
        _reconcile_daily_state(conn, user_id)
        conn.execute(
            f"UPDATE profiles SET {col} = {col} + ? WHERE id = ?",
            (gain, user_id),
        )
        amethyst_reward = _apply_ability_amethyst_reward(conn, user_id)
        conn.commit()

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
    user_id: str = DEFAULT_USER_ID,
    *,
    profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if is_pg_backend():
        from . import pg_db

        return pg_db.list_achievements(user_id=user_id, profile=profile)
    init_db()
    prof = profile if profile is not None else get_profile(user_id)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT achievement_key, unlocked_at FROM user_achievements WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        stats = _compute_achievement_stats(conn, user_id, prof)
    unlocked_map = {r["achievement_key"]: r["unlocked_at"] for r in rows}
    items: list[dict[str, Any]] = []
    for item in ACHIEVEMENT_CATALOG:
        key = item["key"]
        is_unlocked = key in unlocked_map
        _, cur, pct = _evaluate_achievement_progress(key, stats, item["target"])
        if is_unlocked:
            if item.get("comparison") == "lte":
                cur = cur if cur is not None else item["target"]
            else:
                cur = item["target"]
            pct = 100
        items.append(
            {
                **item,
                "tone": TIER_TONE_MAP.get(int(item.get("tier") or 1), item.get("tone") or "sage"),
                "icon_url": f"/static/assets/achievements/{key}.svg",
                "unlocked": is_unlocked,
                "unlocked_at": unlocked_map.get(key),
                "progress_current": cur,
                "progress_target": item["target"],
                "progress_pct": pct,
            }
        )
    return items


def evaluate_and_unlock_achievements(
    session_id: str | None = None,
    user_id: str = DEFAULT_USER_ID,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check all 28 tree milestones after a practice/warmup and persist newly unlocked achievements."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.evaluate_and_unlock_achievements(session_id=session_id, user_id=user_id)
    del session_id  # Evaluated holistically across all user sessions + current profile
    init_db()
    profile = get_profile(user_id)
    with get_conn() as conn:
        stats = _compute_achievement_stats(conn, user_id, profile)
        existing_rows = conn.execute(
            "SELECT achievement_key FROM user_achievements WHERE user_id = ?",
            (user_id,),
        ).fetchall()

    existing_keys = {r["achievement_key"] for r in existing_rows}
    newly_unlocked_keys: list[str] = []
    for item in ACHIEVEMENT_CATALOG:
        key = item["key"]
        if key in existing_keys:
            continue
        qualified, _, _ = _evaluate_achievement_progress(key, stats, item["target"])
        if qualified:
            newly_unlocked_keys.append(key)

    if newly_unlocked_keys:
        with get_conn() as conn:
            for key in newly_unlocked_keys:
                conn.execute(
                    "INSERT OR IGNORE INTO user_achievements (user_id, achievement_key) VALUES (?, ?)",
                    (user_id, key),
                )
            conn.commit()

    all_items = list_achievements(user_id, profile=profile)
    newly_unlocked = [a for a in all_items if a["key"] in set(newly_unlocked_keys)]
    return newly_unlocked, all_items


# =========================================================================
# ADAPTIVE LATENCY TELEMETRY & BAYESIAN-DAMPED EWMA ESTIMATOR
# =========================================================================

_LATENCY_PRIORS: dict[str, dict[str, dict[str, float]]] = {
    "qwen3.8-omni-flash": {
        "warmup": {"base_s": 3.5, "per_audio_s": 0.14, "min_s": 4.0, "max_s": 22.0},
        "practice": {"base_s": 7.0, "per_audio_s": 0.20, "min_s": 7.0, "max_s": 38.0},
    },
    "stepaudio-2.5-asr": {
        "warmup": {"base_s": 1.8, "per_audio_s": 0.04, "min_s": 2.0, "max_s": 12.0},
        "practice": {"base_s": 4.2, "per_audio_s": 0.08, "min_s": 4.0, "max_s": 22.0},
    },
}


def normalize_asr_engine(engine_name: str | None) -> str:
    low = (engine_name or "").lower()
    if "stepaudio" in low:
        return "stepaudio-2.5-asr"
    return "qwen3.8-omni-flash"


def record_analysis_timing(
    *,
    task_type: str,
    asr_engine: str,
    audio_duration_s: float,
    total_ms: int,
) -> None:
    if is_pg_backend():
        from . import pg_db

        pg_db.record_analysis_timing(
            task_type=task_type,
            asr_engine=asr_engine,
            audio_duration_s=audio_duration_s,
            total_ms=total_ms,
        )
        return
    if task_type not in ("warmup", "practice"):
        return
    if "fallback" in (asr_engine or "").lower():
        return
    norm_engine = normalize_asr_engine(asr_engine)
    clamped_audio_s = max(1.0, float(audio_duration_s or 1.0))
    clamped_ms = max(500, min(90000, int(total_ms)))

    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO analysis_timings (id, task_type, asr_engine, audio_duration_s, total_ms)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(uuid.uuid4()), task_type, norm_engine, round(clamped_audio_s, 2), clamped_ms),
        )
        # Keep the latest 30 samples per (task_type, asr_engine)
        conn.execute(
            """
            DELETE FROM analysis_timings
            WHERE task_type = ? AND asr_engine = ?
              AND id NOT IN (
                SELECT id FROM analysis_timings
                WHERE task_type = ? AND asr_engine = ?
                ORDER BY created_at DESC
                LIMIT 30
              )
            """,
            (task_type, norm_engine, task_type, norm_engine),
        )
        conn.commit()


def get_latency_model(active_engine: str | None = None) -> dict[str, Any]:
    """Return calibrated latency linear priors + EWMA scale factors per task_type."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.get_latency_model(active_engine=active_engine)
    norm_engine = normalize_asr_engine(active_engine)
    priors = _LATENCY_PRIORS[norm_engine]
    init_db()

    result: dict[str, Any] = {"engine": norm_engine}
    with get_conn() as conn:
        for task_type in ("warmup", "practice"):
            p = priors[task_type]
            rows = conn.execute(
                """
                SELECT audio_duration_s, total_ms
                FROM analysis_timings
                WHERE task_type = ? AND asr_engine = ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (task_type, norm_engine),
            ).fetchall()

            # Bayesian pseudo-count prior anchored at scale=1.0 with weight k=2.0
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

            # Apply 1.08 P75 safety buffer so countdown slightly under-promises & finishes early
            scale_factor = round((weighted_sum / weight_total) * 1.08, 3)
            result[task_type] = {
                **p,
                "scale_factor": scale_factor,
                "sample_count": len(rows),
            }
    return result


def record_llm_usage(engine: str | None = None, usage: dict[str, Any] | None = None) -> None:
    """Accumulate model-call/token usage into ``llm_usage_daily`` (best effort).

    Called from ``ai_clients`` right after each model response.  Never raises:
    usage accounting must not break the user-facing evaluation pipeline.
    """
    if is_pg_backend():
        from . import pg_db

        pg_db.record_llm_usage(engine=engine, usage=usage)
        return
    try:
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        day = (now + timedelta(hours=8)).date().isoformat()
        usage = usage if isinstance(usage, dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        with get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO llm_usage_daily(day, updated_at) VALUES(?, ?)",
                (day, now.isoformat(timespec="seconds")),
            )
            conn.execute(
                """
                UPDATE llm_usage_daily
                SET model_calls = model_calls + 1,
                    prompt_tokens = prompt_tokens + ?,
                    completion_tokens = completion_tokens + ?,
                    updated_at = ?
                WHERE day = ?
                """,
                (
                    prompt_tokens,
                    completion_tokens,
                    now.isoformat(timespec="seconds"),
                    day,
                ),
            )
            conn.commit()
    except Exception as exc:
        try:
            from . import obs_log

            obs_log.log_event("llm_usage_record_failed", level="warning", error=str(exc)[:160])
        except Exception:
            pass
        return


def record_analysis_log(entry: dict[str, Any]) -> None:
    """Persist a compact, secret-free stage-timing/error record (best effort)."""
    if is_pg_backend():
        from . import pg_db

        pg_db.record_analysis_log(entry)
        return
    try:
        init_db()
        now_s = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat(timespec="seconds")
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO analysis_logs (
                  id, trace_id, task_type, mode_code, user_id, attempt_id, status,
                  audio_duration_s, asr_engine, asr_retried, asr_retry_mode,
                  asr_finish_reason, asr_reasoning_tokens, text_reasoning_tokens,
                  dsp_ms, asr_ms, asr_retry_ms, text_ms, clip_ms, db_ms, total_ms,
                  error_code, error_msg, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    str(uuid.uuid4()),
                    str(entry.get("trace_id") or "")[:32],
                    str(entry.get("task_type") or "")[:24],
                    str(entry.get("mode_code") or "")[:16] or None,
                    str(entry.get("user_id") or "")[:64] or None,
                    str(entry.get("attempt_id") or "")[:64] or None,
                    str(entry.get("status") or "ok")[:16],
                    round(float(entry.get("audio_duration_s") or 0.0), 2),
                    str(entry.get("asr_engine") or "")[:80] or None,
                    1 if entry.get("asr_retried") else 0,
                    str(entry.get("asr_retry_mode") or "")[:32] or None,
                    str(entry.get("asr_finish_reason") or "")[:32] or None,
                    int(entry.get("asr_reasoning_tokens") or 0),
                    int(entry.get("text_reasoning_tokens") or 0),
                    int(entry.get("dsp_ms") or 0),
                    int(entry.get("asr_ms") or 0),
                    int(entry.get("asr_retry_ms") or 0),
                    int(entry.get("text_ms") or 0),
                    int(entry.get("clip_ms") or 0),
                    int(entry.get("db_ms") or 0),
                    int(entry.get("total_ms") or 0),
                    str(entry.get("error_code") or "")[:64] or None,
                    str(entry.get("error_msg") or "")[:480] or None,
                    now_s,
                ),
            )
            conn.execute(
                """
                DELETE FROM analysis_logs
                WHERE id NOT IN (
                  SELECT id FROM analysis_logs ORDER BY created_at DESC, rowid DESC LIMIT 200
                )
                """
            )
            conn.commit()
    except Exception as exc:
        try:
            from . import obs_log

            obs_log.log_event("analysis_log_write_failed", level="warning", error=str(exc)[:160])
        except Exception:
            pass


def _result_now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat(timespec="seconds")


def mark_analysis_result_running(attempt_id: str, kind: str, user_id: str) -> None:
    """Upsert a fresh ``running`` marker so a disconnected client can recover later."""
    if not attempt_id or not kind:
        return
    if is_pg_backend():
        from . import pg_db

        pg_db.mark_analysis_result_running(attempt_id, kind, user_id)
        return
    try:
        init_db()
        now_s = _result_now_iso()
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO analysis_results (
                  attempt_id, kind, user_id, status, result_json,
                  error_code, error_msg, created_at, updated_at
                ) VALUES (?,?,?,'running',NULL,NULL,NULL,?,?)
                ON CONFLICT(attempt_id, kind) DO UPDATE SET
                  user_id = excluded.user_id,
                  status = 'running',
                  result_json = NULL,
                  error_code = NULL,
                  error_msg = NULL,
                  updated_at = excluded.updated_at
                WHERE analysis_results.status != 'done'
                """,
                (attempt_id, kind, user_id, now_s, now_s),
            )
            conn.commit()
    except Exception as exc:
        _log_result_write_failure("mark_running", exc)


def save_analysis_result(
    attempt_id: str, kind: str, user_id: str, result: dict[str, Any]
) -> None:
    """Persist the final response JSON keyed by attempt so retries/network drops can recover it."""
    if not attempt_id or not kind:
        return
    if is_pg_backend():
        from . import pg_db

        pg_db.save_analysis_result(attempt_id, kind, user_id, result)
        return
    try:
        payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        now_s = _result_now_iso()
        init_db()
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO analysis_results (
                  attempt_id, kind, user_id, status, result_json,
                  error_code, error_msg, created_at, updated_at
                ) VALUES (?,?,?,'done',?,NULL,NULL,?,?)
                ON CONFLICT(attempt_id, kind) DO UPDATE SET
                  user_id = excluded.user_id,
                  status = 'done',
                  result_json = excluded.result_json,
                  error_code = NULL,
                  error_msg = NULL,
                  updated_at = excluded.updated_at
                """,
                (attempt_id, kind, user_id, payload, now_s, now_s),
            )
            # Recovery is only useful for minutes after a request; keep the table bounded.
            cutoff = (
                datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=48)
            ).isoformat(timespec="seconds")
            conn.execute(
                "DELETE FROM analysis_results WHERE updated_at < ? AND NOT (attempt_id = ? AND kind = ?)",
                (cutoff, attempt_id, kind),
            )
            conn.commit()
    except Exception as exc:
        _log_result_write_failure("save", exc)


def mark_analysis_result_failed(
    attempt_id: str, kind: str, user_id: str, error_code: str, error_msg: str
) -> None:
    """Mark a running analysis failed (never overwrite an already-saved result)."""
    if not attempt_id or not kind:
        return
    if is_pg_backend():
        from . import pg_db

        pg_db.mark_analysis_result_failed(attempt_id, kind, user_id, error_code, error_msg)
        return
    try:
        init_db()
        with get_conn() as conn:
            conn.execute(
                """
                UPDATE analysis_results
                SET status = 'failed', error_code = ?, error_msg = ?, updated_at = ?
                WHERE attempt_id = ? AND kind = ? AND user_id = ? AND status != 'done'
                """,
                (
                    str(error_code or "")[:64] or None,
                    str(error_msg or "")[:240] or None,
                    _result_now_iso(),
                    attempt_id,
                    kind,
                    user_id,
                ),
            )
            conn.commit()
    except Exception as exc:
        _log_result_write_failure("mark_failed", exc)


def get_analysis_result(attempt_id: str, kind: str, user_id: str) -> dict[str, Any] | None:
    """Return ``{status, result, error_code, error_msg, updated_at}`` for an owned attempt."""
    if not attempt_id or not kind or not user_id:
        return None
    if is_pg_backend():
        from . import pg_db

        return pg_db.get_analysis_result(attempt_id, kind, user_id)
    try:
        init_db()
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT status, result_json, error_code, error_msg, updated_at
                FROM analysis_results
                WHERE attempt_id = ? AND kind = ? AND user_id = ?
                """,
                (attempt_id, kind, user_id),
            ).fetchone()
        if row is None:
            return None
        result = None
        if row["result_json"]:
            try:
                result = json.loads(row["result_json"])
            except (TypeError, ValueError):
                result = None
        return {
            "status": str(row["status"] or "running"),
            "result": result,
            "error_code": row["error_code"],
            "error_msg": row["error_msg"],
            "updated_at": row["updated_at"],
        }
    except Exception as exc:
        _log_result_write_failure("get", exc)
        return None


def _log_result_write_failure(stage: str, exc: Exception) -> None:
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


_ASR_ENGINE_CACHE: dict[str, Any] = {"val": None, "ts": 0.0}


def invalidate_asr_engine_cache() -> None:
    _ASR_ENGINE_CACHE["ts"] = 0.0
    _ASR_ENGINE_CACHE["val"] = None


def get_asr_engine_override() -> str | None:
    """Return persisted admin ASR engine override ('omni' | 'stepfun') or None (auto)."""
    import time as _time

    now = _time.monotonic()
    if now - float(_ASR_ENGINE_CACHE["ts"]) < 5.0:
        return _ASR_ENGINE_CACHE["val"]
    val: str | None = None
    try:
        if is_pg_backend():
            from . import pg_client

            row = pg_client.select("trial_config", {"id": "eq.1", "select": "asr_engine"}, single=True)
            raw = str((row or {}).get("asr_engine") or "").strip().lower()
        else:
            init_db()
            with get_conn() as conn:
                row = conn.execute("SELECT asr_engine FROM trial_config WHERE id = 1").fetchone()
            raw = str(row["asr_engine"] or "").strip().lower() if row else ""
        if raw in ("omni", "stepfun"):
            val = raw
    except Exception:
        # Column may not exist yet before running migrations/004_asr_engine_setting.sql
        val = None
    _ASR_ENGINE_CACHE["val"] = val
    _ASR_ENGINE_CACHE["ts"] = now
    return val


def list_analysis_logs(limit: int = 40) -> list[dict[str, Any]]:
    """Return newest analysis stage-timing/error logs for /admin."""
    clamped = max(1, min(100, int(limit or 40)))
    if is_pg_backend():
        from . import pg_db

        return pg_db.list_analysis_logs(limit=clamped)
    init_db()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT trace_id, task_type, mode_code, user_id, attempt_id, status,
                   audio_duration_s, asr_engine, asr_retried, asr_retry_mode,
                   asr_finish_reason, asr_reasoning_tokens, text_reasoning_tokens,
                   dsp_ms, asr_ms, asr_retry_ms, text_ms, clip_ms, db_ms, total_ms,
                   error_code, error_msg, created_at
            FROM analysis_logs
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?
            """,
            (clamped,),
        ).fetchall()
    return [dict(r) for r in rows]


def user_owns_clip(user_id: str, safe_name: str) -> bool:
    """Return True if ``safe_name`` belongs to a practice session owned by ``user_id``."""
    if is_pg_backend():
        from . import pg_db

        return pg_db.user_owns_clip(user_id, safe_name)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM practice_sessions WHERE user_id = ? AND "
            "(highlight_clip_url IN (?, ?) OR improve_clip_url IN (?, ?)) LIMIT 1",
            (
                user_id,
                f"/api/clips/{safe_name}",
                f"/clips/{safe_name}",
                f"/api/clips/{safe_name}",
                f"/clips/{safe_name}",
            ),
        ).fetchone()
    return row is not None
