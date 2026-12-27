-- ============================================================
-- iTALK EdgeOne Makers PostgreSQL Migration 004: asr_engine switch
-- Safe additive migration (run in EdgeOne PostgreSQL SQL Editor).
-- Allows /admin to switch active ASR between 'omni' and 'stepfun'.
-- ============================================================

ALTER TABLE trial_config
  ADD COLUMN IF NOT EXISTS asr_engine TEXT DEFAULT 'auto';
