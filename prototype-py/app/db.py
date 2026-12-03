"""Local SQLite persistence aligned 1:1 with the Supabase PostgreSQL schema."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CLIPS_DIR = DATA_DIR / "clips"
DB_PATH = DATA_DIR / "italk.db"

DEFAULT_USER_ID = "local-mvp-user"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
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
            """
        )
        cur = conn.execute("SELECT id FROM profiles WHERE id = ?", (DEFAULT_USER_ID,))
        if cur.fetchone() is None:
            conn.execute(
                """
                INSERT INTO profiles (id, nickname, current_streak, longest_streak, streak_freeze_left,
                                      xp_agility, xp_structure, xp_composure, quota_reset_date)
                VALUES (?, ?, 0, 0, 1, 20, 20, 20, ?)
                """,
                (DEFAULT_USER_ID, "即席练习者", date.today().isoformat()),
            )
        conn.commit()


def get_profile(user_id: str = DEFAULT_USER_ID) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM profiles WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            init_db()
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (user_id,)).fetchone()
        profile = dict(row)
        today_str = date.today().isoformat()
        completed_today = (
            conn.execute(
                "SELECT COUNT(*) FROM practice_sessions WHERE user_id = ? AND session_date = ?",
                (user_id, today_str),
            ).fetchone()[0]
            > 0
        )
        profile["completed_today"] = completed_today
        profile["levels"] = {
            "agility": _xp_to_level(profile["xp_agility"]),
            "structure": _xp_to_level(profile["xp_structure"]),
            "composure": _xp_to_level(profile["xp_composure"]),
        }
        return profile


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
    if warmup_type:
        agility_gain += 5

    with get_conn() as conn:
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

        row = conn.execute("SELECT * FROM profiles WHERE id = ?", (user_id,)).fetchone()
        p = dict(row)
        last_date_str = p.get("last_practice_date")
        streak = int(p.get("current_streak") or 0)
        longest = int(p.get("longest_streak") or 0)
        freeze_left = int(p.get("streak_freeze_left") or 0)

        if last_date_str == today_str:
            pass
        elif last_date_str is None:
            streak = 1
        else:
            last_dt = date.fromisoformat(last_date_str)
            delta = (today - last_dt).days
            if delta == 1:
                streak += 1
            elif delta == 2 and freeze_left > 0:
                streak += 1
                freeze_left -= 1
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
        conn.commit()

    return {
        "session_id": session_id,
        "xp_gains": {
            "agility": agility_gain,
            "structure": structure_gain,
            "composure": composure_gain,
        },
        "profile": get_profile(user_id),
    }


def save_reflection(
    session_id: str,
    reflection_good: str,
    reflection_next_focus: str,
) -> dict[str, Any] | None:
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE practice_sessions
            SET reflection_good = ?, reflection_next_focus = ?
            WHERE id = ?
            """,
            (reflection_good.strip(), reflection_next_focus.strip(), session_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM practice_sessions WHERE id = ?", (session_id,)).fetchone()
        return _deserialize_session(dict(row))


def list_recent_sessions(
    limit: int = 14,
    user_id: str = DEFAULT_USER_ID,
) -> list[dict[str, Any]]:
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
