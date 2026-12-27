-- ============================================================
-- iTALK EdgeOne Makers PostgreSQL Migration 003: analysis_logs
-- Safe additive migration (run in EdgeOne PostgreSQL SQL Editor).
-- Stores stage-level timing & error metadata (zero secrets/audio/transcripts).
-- ============================================================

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

ALTER TABLE analysis_logs ENABLE ROW LEVEL SECURITY;
