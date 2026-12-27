-- ============================================================
-- iTALK EdgeOne Makers PostgreSQL Migration 001: Schema + RLS
-- Target region: ap-singapore (Global excluding Mainland China)
-- Binding alias: ITALK_PG (ITALK_PG_URL / ITALK_PG_SECRET_KEY)
--
-- Notes:
-- 1. All date/timestamp columns use TEXT in ISO-8601 format
--    ("YYYY-MM-DD" or naive UTC "YYYY-MM-DDTHH:MM:SS") to stay
--    100% compatible with the SQLite prototype and API responses.
-- 2. ALL 18 tables enable Row Level Security (RLS) with NO
--    permissive anon/authenticated policies. Only server-side
--    ITALK_PG_SECRET_KEY (service_role) may read or write data.
-- 3. Execute this file first in EdgeOne PostgreSQL SQL Editor,
--    then execute migrations/002_rpc_functions.sql.
-- ============================================================

-- ------------------------------------------------------------
-- Business tables (6)
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS profiles (
  id TEXT PRIMARY KEY,
  nickname TEXT DEFAULT '即席练习者',
  current_streak INTEGER DEFAULT 0,
  longest_streak INTEGER DEFAULT 0,
  streak_freeze_left INTEGER DEFAULT 1,
  xp_agility INTEGER DEFAULT 0,
  xp_structure INTEGER DEFAULT 0,
  xp_composure INTEGER DEFAULT 0,
  last_practice_date TEXT,
  daily_quota_used INTEGER DEFAULT 0,
  quota_reset_date TEXT,
  amethysts INTEGER DEFAULT 5,
  energy INTEGER DEFAULT 5,
  energy_reset_date TEXT,
  ability_reward_level INTEGER DEFAULT 1,
  streak_protected_date TEXT,
  practice_language TEXT DEFAULT 'zh',
  best_twister_3rep_s DOUBLE PRECISION,
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS')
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
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS')
);
CREATE INDEX IF NOT EXISTS idx_practice_sessions_user_date
  ON practice_sessions(user_id, session_date, created_at);

CREATE TABLE IF NOT EXISTS weekly_reports (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  week_start TEXT NOT NULL,
  summary_metrics TEXT NOT NULL,
  highlight_compare TEXT NOT NULL,
  ai_weekly_advice TEXT NOT NULL,
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS'),
  UNIQUE (user_id, week_start)
);

CREATE TABLE IF NOT EXISTS daily_combo_overrides (
  user_id TEXT NOT NULL,
  combo_date TEXT NOT NULL,
  warmup_code TEXT NOT NULL,
  practice_code TEXT NOT NULL,
  reroll_count INTEGER DEFAULT 1,
  combo_json TEXT NOT NULL,
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS'),
  PRIMARY KEY (user_id, combo_date)
);

CREATE TABLE IF NOT EXISTS user_achievements (
  user_id TEXT NOT NULL,
  achievement_key TEXT NOT NULL,
  unlocked_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS'),
  PRIMARY KEY (user_id, achievement_key)
);

CREATE TABLE IF NOT EXISTS analysis_timings (
  id TEXT PRIMARY KEY,
  task_type TEXT NOT NULL,
  asr_engine TEXT NOT NULL,
  audio_duration_s DOUBLE PRECISION NOT NULL,
  total_ms INTEGER NOT NULL,
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS')
);
CREATE INDEX IF NOT EXISTS idx_analysis_timings_lookup
  ON analysis_timings(task_type, asr_engine, created_at DESC);

CREATE TABLE IF NOT EXISTS analysis_logs (
  id TEXT PRIMARY KEY,
  trace_id TEXT NOT NULL,
  task_type TEXT NOT NULL,
  mode_code TEXT,
  user_id TEXT,
  attempt_id TEXT,
  status TEXT NOT NULL,
  audio_duration_s DOUBLE PRECISION DEFAULT 0,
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
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS')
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
  created_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS'),
  updated_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS'),
  PRIMARY KEY (attempt_id, kind)
);
CREATE INDEX IF NOT EXISTS idx_analysis_results_user_updated
  ON analysis_results(user_id, updated_at DESC);

-- ------------------------------------------------------------
-- User system & LLM guard tables (12)
-- ------------------------------------------------------------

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
  updated_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS')
);

CREATE TABLE IF NOT EXISTS guest_trials (
  device_hash TEXT PRIMARY KEY,
  ip_hash TEXT,
  created_at TEXT NOT NULL,
  completed_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_events (
  id BIGSERIAL PRIMARY KEY,
  account_id TEXT,
  kind TEXT NOT NULL,
  ip_hash TEXT,
  meta TEXT,
  created_at TEXT DEFAULT to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD"T"HH24:MI:SS')
);

-- ------------------------------------------------------------
-- Idempotent seed data
-- ------------------------------------------------------------

INSERT INTO trial_seats(seat_no)
SELECT generate_series(1, 20)
ON CONFLICT (seat_no) DO NOTHING;

INSERT INTO trial_config(id, signup_open)
VALUES (1, 0)
ON CONFLICT (id) DO NOTHING;

INSERT INTO llm_slots(slot_no)
SELECT generate_series(1, 2)
ON CONFLICT (slot_no) DO NOTHING;

-- ------------------------------------------------------------
-- Row Level Security (RLS): deny all anon/authenticated access.
-- Only service_role (ITALK_PG_SECRET_KEY) bypasses RLS.
-- ------------------------------------------------------------

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE practice_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE weekly_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE daily_combo_overrides ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_achievements ENABLE ROW LEVEL SECURITY;
ALTER TABLE analysis_timings ENABLE ROW LEVEL SECURITY;
ALTER TABLE analysis_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE analysis_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE trial_seats ENABLE ROW LEVEL SECURITY;
ALTER TABLE trial_config ENABLE ROW LEVEL SECURITY;
ALTER TABLE email_otps ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE rate_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE login_guards ENABLE ROW LEVEL SECURITY;
ALTER TABLE practice_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE llm_slots ENABLE ROW LEVEL SECURITY;
ALTER TABLE llm_usage_daily ENABLE ROW LEVEL SECURITY;
ALTER TABLE guest_trials ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
