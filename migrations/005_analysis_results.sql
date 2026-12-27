-- ============================================================
-- iTALK EdgeOne Makers PostgreSQL Migration 005: analysis_results
-- Safe additive migration (run in EdgeOne PostgreSQL SQL Editor).
-- Stores the final warmup/practice response JSON keyed by
-- (attempt_id, kind) so /api/analysis/result can recover a result
-- after an early client/link disconnect and retries can be idempotent.
-- Contains the user's own feedback only; service_role access only
-- (RLS denies anon/authenticated, same as all other tables).
-- ============================================================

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

ALTER TABLE analysis_results ENABLE ROW LEVEL SECURITY;
