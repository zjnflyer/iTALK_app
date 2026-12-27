-- ============================================================
-- iTALK EdgeOne Makers PostgreSQL Migration 002: Atomic RPCs
-- Execute AFTER migrations/001_init_pg.sql.
--
-- EdgeOne Makers PostgreSQL exposes a PostgREST-compatible HTTPS
-- Data API (one SQL statement per HTTP request). Multi-table and
-- concurrency-sensitive operations are encapsulated here as
-- SECURITY DEFINER plpgsql functions invoked via POST /rpc/<fn>.
-- ============================================================

-- 1. Fixed-window rate limit counter (atomic)
CREATE OR REPLACE FUNCTION rpc_bump_rate_limit(
  p_bucket TEXT,
  p_window_start TEXT
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_count INTEGER;
BEGIN
  INSERT INTO rate_limits(bucket, window_start, count)
  VALUES (p_bucket, p_window_start, 1)
  ON CONFLICT (bucket) DO UPDATE
    SET count = CASE
          WHEN rate_limits.window_start = EXCLUDED.window_start
            THEN rate_limits.count + 1
          ELSE 1
        END,
        window_start = EXCLUDED.window_start
  RETURNING count INTO v_count;
  RETURN v_count;
END;
$$;

-- 2. Login failure guard (2 tries -> 60s lock)
CREATE OR REPLACE FUNCTION rpc_record_login_failure(
  p_guard_key TEXT,
  p_now TEXT,
  p_locked_until TEXT,
  p_max_failures INTEGER
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_row login_guards%ROWTYPE;
  v_failures INTEGER;
BEGIN
  INSERT INTO login_guards(guard_key, fail_count, locked_until)
  VALUES (p_guard_key, 0, NULL)
  ON CONFLICT (guard_key) DO NOTHING;

  SELECT * INTO v_row
  FROM login_guards
  WHERE guard_key = p_guard_key
  FOR UPDATE;

  IF v_row.locked_until IS NOT NULL AND v_row.locked_until > p_now THEN
    RETURN jsonb_build_object(
      'locked', TRUE,
      'locked_until', v_row.locked_until,
      'fail_count', v_row.fail_count
    );
  END IF;

  IF v_row.locked_until IS NOT NULL THEN
    v_failures := 1;
  ELSE
    v_failures := COALESCE(v_row.fail_count, 0) + 1;
  END IF;

  IF v_failures >= p_max_failures THEN
    UPDATE login_guards
    SET fail_count = v_failures, locked_until = p_locked_until
    WHERE guard_key = p_guard_key;
    RETURN jsonb_build_object(
      'locked', TRUE,
      'locked_until', p_locked_until,
      'fail_count', v_failures
    );
  END IF;

  UPDATE login_guards
  SET fail_count = v_failures, locked_until = NULL
  WHERE guard_key = p_guard_key;

  RETURN jsonb_build_object(
    'locked', FALSE,
    'locked_until', NULL,
    'fail_count', v_failures
  );
END;
$$;

-- 3. Issue OTP (invalidates prior unused OTPs for same email+purpose)
CREATE OR REPLACE FUNCTION rpc_issue_otp(
  p_id TEXT,
  p_email_canonical TEXT,
  p_purpose TEXT,
  p_code_hash TEXT,
  p_expires_at TEXT,
  p_now TEXT
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  UPDATE email_otps
  SET consumed_at = p_now
  WHERE email_canonical = p_email_canonical
    AND purpose = p_purpose
    AND consumed_at IS NULL;

  INSERT INTO email_otps(id, email_canonical, purpose, code_hash, expires_at, attempts, created_at)
  VALUES (p_id, p_email_canonical, p_purpose, p_code_hash, p_expires_at, 0, p_now);
END;
$$;

-- 4. Atomic signup redemption (invite + OTP + unique email/device + seat claim)
-- NOTE: On wrong OTP, returns {ok:false, code:'OTP_INVALID'} WITHOUT raising,
-- so the incremented attempts counter commits cleanly!
CREATE OR REPLACE FUNCTION rpc_redeem_signup(
  p_account_id TEXT,
  p_email TEXT,
  p_email_canonical TEXT,
  p_invite_hash TEXT,
  p_otp_code_hash TEXT,
  p_gesture_hash TEXT,
  p_gesture_salt TEXT,
  p_device_hash TEXT,
  p_ip_hash TEXT,
  p_ua_hash TEXT,
  p_review_shared_ip BOOLEAN,
  p_now TEXT,
  p_cutoff_24h TEXT,
  p_today TEXT,
  p_otp_max_attempts INTEGER
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_cfg trial_config%ROWTYPE;
  v_otp email_otps%ROWTYPE;
  v_seat_no INTEGER;
  v_flags JSONB := '{}'::jsonb;
  v_status TEXT := 'active';
  v_shared BOOLEAN := FALSE;
  v_device_reused BOOLEAN := FALSE;
BEGIN
  -- 1) Validate trial config & invite code
  SELECT * INTO v_cfg FROM trial_config WHERE id = 1 FOR SHARE;
  IF NOT FOUND OR COALESCE(v_cfg.signup_open, 0) = 0 THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'SIGNUP_CLOSED');
  END IF;
  IF v_cfg.invite_code_hash IS NULL OR v_cfg.invite_code_hash <> p_invite_hash THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'INVITE_INVALID');
  END IF;
  IF v_cfg.invite_expires_at IS NOT NULL AND v_cfg.invite_expires_at <= p_now THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'INVITE_EXPIRED');
  END IF;

  -- 2) Lock latest unconsumed signup OTP and verify without consuming yet
  SELECT * INTO v_otp
  FROM email_otps
  WHERE email_canonical = p_email_canonical
    AND purpose = 'signup'
    AND consumed_at IS NULL
  ORDER BY created_at DESC, id DESC
  LIMIT 1
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_INVALID');
  END IF;
  IF v_otp.expires_at <= p_now THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_EXPIRED');
  END IF;
  IF COALESCE(v_otp.attempts, 0) >= p_otp_max_attempts THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_TOO_MANY');
  END IF;
  IF v_otp.code_hash <> p_otp_code_hash THEN
    UPDATE email_otps SET attempts = COALESCE(attempts, 0) + 1 WHERE id = v_otp.id;
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_INVALID');
  END IF;

  -- 3) Check email/device uniqueness and claim lowest free seat BEFORE consuming OTP
  IF EXISTS (SELECT 1 FROM accounts WHERE email_canonical = p_email_canonical) THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'EMAIL_TAKEN');
  END IF;
  IF p_device_hash IS NOT NULL AND p_device_hash <> '' AND EXISTS (
    SELECT 1 FROM accounts WHERE signup_device_hash = p_device_hash AND status <> 'disabled'
  ) THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'DEVICE_USED');
  END IF;

  SELECT seat_no INTO v_seat_no
  FROM trial_seats
  WHERE account_id IS NULL
  ORDER BY seat_no ASC
  LIMIT 1
  FOR UPDATE SKIP LOCKED;

  IF v_seat_no IS NULL THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'SEAT_FULL');
  END IF;

  -- 4) Shared-IP 24h pending_review & historical device reuse flags
  IF p_ip_hash IS NOT NULL AND p_ip_hash <> '' THEN
    SELECT EXISTS (
      SELECT 1 FROM accounts
      WHERE signup_ip_hash = p_ip_hash
        AND created_at >= p_cutoff_24h
        AND status <> 'disabled'
    ) INTO v_shared;
  END IF;
  IF v_shared THEN
    v_flags := v_flags || jsonb_build_object('shared_ip', TRUE);
    IF p_review_shared_ip THEN
      v_status := 'pending_review';
    END IF;
  END IF;

  IF p_device_hash IS NOT NULL AND p_device_hash <> '' THEN
    SELECT EXISTS (
      SELECT 1 FROM accounts WHERE signup_device_hash = p_device_hash
    ) INTO v_device_reused;
    IF v_device_reused THEN
      v_flags := v_flags || jsonb_build_object('device_reused_history', TRUE);
    END IF;
  END IF;

  -- 5) Consume OTP, create account, assign seat, ensure profile, write audit
  BEGIN
    UPDATE email_otps SET consumed_at = p_now WHERE id = v_otp.id;

    INSERT INTO accounts(
      id, role, username, email, email_canonical, status,
      gesture_hash, gesture_salt, gesture_updated_at,
      signup_device_hash, signup_ip_hash, signup_ua_hash,
      flags, created_at, last_login_at
    ) VALUES (
      p_account_id, 'user', NULL, p_email, p_email_canonical, v_status,
      p_gesture_hash, p_gesture_salt, p_now,
      NULLIF(p_device_hash, ''), p_ip_hash, p_ua_hash,
      v_flags::text, p_now, p_now
    );

    UPDATE trial_seats
    SET account_id = p_account_id, assigned_at = p_now
    WHERE seat_no = v_seat_no;

    INSERT INTO profiles(
      id, nickname, current_streak, longest_streak, streak_freeze_left,
      xp_agility, xp_structure, xp_composure, quota_reset_date,
      amethysts, energy, energy_reset_date, ability_reward_level,
      streak_protected_date, practice_language
    ) VALUES (
      p_account_id, '即席练习者', 0, 0, 1,
      0, 0, 0, p_today,
      5, 5, p_today, 1,
      NULL, 'zh'
    ) ON CONFLICT (id) DO NOTHING;

    INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
    VALUES (
      p_account_id, 'signup', p_ip_hash,
      jsonb_build_object('status', v_status, 'seat_no', v_seat_no)::text,
      p_now
    );
  EXCEPTION WHEN unique_violation THEN
    IF SQLERRM ILIKE '%email_canonical%' THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'EMAIL_TAKEN');
    ELSIF SQLERRM ILIKE '%device%' THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'DEVICE_USED');
    END IF;
    RAISE;
  END;

  RETURN jsonb_build_object(
    'ok', TRUE,
    'account_id', p_account_id,
    'seat_no', v_seat_no,
    'status', v_status
  );
END;
$$;

-- 5. Atomic gesture reset via OTP (never allows admin reset)
CREATE OR REPLACE FUNCTION rpc_reset_gesture(
  p_email_canonical TEXT,
  p_otp_code_hash TEXT,
  p_gesture_hash TEXT,
  p_gesture_salt TEXT,
  p_now TEXT,
  p_ip_hash TEXT,
  p_otp_max_attempts INTEGER
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_acct accounts%ROWTYPE;
  v_otp email_otps%ROWTYPE;
BEGIN
  SELECT * INTO v_acct
  FROM accounts
  WHERE email_canonical = p_email_canonical
  LIMIT 1
  FOR UPDATE;

  SELECT * INTO v_otp
  FROM email_otps
  WHERE email_canonical = p_email_canonical
    AND purpose = 'reset'
    AND consumed_at IS NULL
  ORDER BY created_at DESC, id DESC
  LIMIT 1
  FOR UPDATE;

  IF v_acct.id IS NULL OR v_acct.status = 'disabled' OR v_acct.role = 'admin' THEN
    IF v_otp.id IS NOT NULL AND v_otp.expires_at > p_now AND COALESCE(v_otp.attempts, 0) < p_otp_max_attempts THEN
      IF v_otp.code_hash <> p_otp_code_hash THEN
        UPDATE email_otps SET attempts = COALESCE(attempts, 0) + 1 WHERE id = v_otp.id;
      ELSE
        UPDATE email_otps SET consumed_at = p_now WHERE id = v_otp.id;
      END IF;
    END IF;
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_INVALID_GENERIC');
  END IF;

  IF v_otp.id IS NULL THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_INVALID');
  END IF;
  IF v_otp.expires_at <= p_now THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_EXPIRED');
  END IF;
  IF COALESCE(v_otp.attempts, 0) >= p_otp_max_attempts THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_TOO_MANY');
  END IF;
  IF v_otp.code_hash <> p_otp_code_hash THEN
    UPDATE email_otps SET attempts = COALESCE(attempts, 0) + 1 WHERE id = v_otp.id;
    RETURN jsonb_build_object('ok', FALSE, 'code', 'OTP_INVALID');
  END IF;

  UPDATE email_otps SET consumed_at = p_now WHERE id = v_otp.id;
  UPDATE accounts
  SET gesture_hash = p_gesture_hash,
      gesture_salt = p_gesture_salt,
      gesture_updated_at = p_now
  WHERE id = v_acct.id;

  UPDATE auth_sessions
  SET revoked_at = p_now
  WHERE account_id = v_acct.id AND revoked_at IS NULL;

  DELETE FROM login_guards WHERE guard_key = 'acct:' || v_acct.id;
  DELETE FROM rate_limits WHERE bucket = 'gesture-fail:' || v_acct.id;

  INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
  VALUES (v_acct.id, 'gesture_reset', p_ip_hash, '{}', p_now);

  RETURN jsonb_build_object('ok', TRUE, 'account_id', v_acct.id);
END;
$$;

-- 6. Expire stale pending_review accounts (>24h)
CREATE OR REPLACE FUNCTION rpc_expire_stale_pending(
  p_cutoff TEXT,
  p_now TEXT
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_rec RECORD;
  v_count INTEGER := 0;
BEGIN
  FOR v_rec IN
    SELECT id FROM accounts
    WHERE status = 'pending_review' AND created_at < p_cutoff
    FOR UPDATE SKIP LOCKED
  LOOP
    UPDATE accounts SET status = 'disabled' WHERE id = v_rec.id;
    UPDATE trial_seats SET account_id = NULL, assigned_at = NULL WHERE account_id = v_rec.id;
    UPDATE auth_sessions SET revoked_at = p_now WHERE account_id = v_rec.id AND revoked_at IS NULL;
    INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
    VALUES (v_rec.id, 'pending_review_timeout', NULL, '{}', p_now);
    v_count := v_count + 1;
  END LOOP;
  RETURN v_count;
END;
$$;

-- 7. Start practice attempt (atomic daily energy reconcile + cap + charge)
CREATE OR REPLACE FUNCTION rpc_start_practice_attempt(
  p_user_id TEXT,
  p_attempt_id TEXT,
  p_now TEXT,
  p_expires_at TEXT,
  p_today TEXT,
  p_yesterday TEXT,
  p_max_active INTEGER,
  p_cost INTEGER,
  p_energy_max INTEGER,
  p_shield_max INTEGER,
  p_amethyst_gift INTEGER,
  p_shield_gift INTEGER
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_prof profiles%ROWTYPE;
  v_energy INTEGER;
  v_freeze INTEGER;
  v_anchor TEXT;
  v_delta INTEGER;
  v_missed INTEGER;
  v_active INTEGER;
BEGIN
  INSERT INTO profiles(
    id, nickname, current_streak, longest_streak, streak_freeze_left,
    xp_agility, xp_structure, xp_composure, quota_reset_date,
    amethysts, energy, energy_reset_date, ability_reward_level,
    streak_protected_date, practice_language
  ) VALUES (
    p_user_id, '即席练习者', 0, 0, p_shield_gift,
    0, 0, 0, p_today,
    p_amethyst_gift, p_energy_max, p_today, 1,
    NULL, 'zh'
  ) ON CONFLICT (id) DO NOTHING;

  SELECT * INTO v_prof FROM profiles WHERE id = p_user_id FOR UPDATE;

  v_energy := COALESCE(v_prof.energy, p_energy_max);
  IF v_prof.energy_reset_date IS DISTINCT FROM p_today THEN
    v_energy := p_energy_max;
    UPDATE profiles SET energy = v_energy, energy_reset_date = p_today WHERE id = p_user_id;
  ELSIF v_energy < 0 OR v_energy > p_energy_max THEN
    v_energy := GREATEST(0, LEAST(p_energy_max, v_energy));
    UPDATE profiles SET energy = v_energy WHERE id = p_user_id;
  END IF;

  v_freeze := GREATEST(0, LEAST(p_shield_max, COALESCE(v_prof.streak_freeze_left, 0)));
  IF COALESCE(v_prof.current_streak, 0) > 0 AND v_prof.last_practice_date IS NOT NULL THEN
    IF v_prof.streak_protected_date IS NOT NULL THEN
      v_anchor := GREATEST(v_prof.last_practice_date, v_prof.streak_protected_date);
    ELSE
      v_anchor := v_prof.last_practice_date;
    END IF;
    BEGIN
      v_delta := p_today::date - v_anchor::date;
    EXCEPTION WHEN OTHERS THEN
      v_delta := 0;
    END;
    IF v_delta >= 2 THEN
      v_missed := v_delta - 1;
      IF v_freeze >= v_missed THEN
        v_freeze := v_freeze - v_missed;
        UPDATE profiles
        SET streak_freeze_left = v_freeze, streak_protected_date = p_yesterday
        WHERE id = p_user_id;
      ELSE
        UPDATE profiles
        SET streak_freeze_left = 0, current_streak = 0, streak_protected_date = NULL
        WHERE id = p_user_id;
      END IF;
    END IF;
  END IF;

  SELECT COUNT(*) INTO v_active
  FROM practice_attempts
  WHERE expires_at > p_now;

  IF v_active >= p_max_active THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_BUSY', 'energy', v_energy);
  END IF;

  IF v_energy < p_cost THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ENERGY_INSUFFICIENT', 'energy', v_energy);
  END IF;

  UPDATE profiles SET energy = v_energy - p_cost WHERE id = p_user_id;
  INSERT INTO practice_attempts(id, account_id, created_at, expires_at)
  VALUES (p_attempt_id, p_user_id, p_now, p_expires_at);

  RETURN jsonb_build_object('ok', TRUE, 'attempt_id', p_attempt_id, 'energy', v_energy - p_cost);
END;
$$;

-- 8. Claim warmup or practice step once per attempt
CREATE OR REPLACE FUNCTION rpc_claim_attempt_step(
  p_attempt_id TEXT,
  p_user_id TEXT,
  p_kind TEXT,
  p_now TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_row practice_attempts%ROWTYPE;
BEGIN
  IF p_attempt_id IS NULL OR p_attempt_id = '' THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_REQUIRED');
  END IF;

  SELECT * INTO v_row
  FROM practice_attempts
  WHERE id = p_attempt_id AND account_id = p_user_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_INVALID');
  END IF;
  IF v_row.expires_at <= p_now THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_EXPIRED');
  END IF;

  IF p_kind = 'warmup' THEN
    IF v_row.warmup_claimed_at IS NOT NULL THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_ALREADY_CLAIMED');
    END IF;
    UPDATE practice_attempts SET warmup_claimed_at = p_now WHERE id = p_attempt_id;
  ELSIF p_kind = 'practice' THEN
    IF v_row.warmup_done_at IS NULL THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'WARMUP_REQUIRED');
    END IF;
    IF v_row.practice_claimed_at IS NOT NULL THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_ALREADY_CLAIMED');
    END IF;
    UPDATE practice_attempts SET practice_claimed_at = p_now WHERE id = p_attempt_id;
  ELSE
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ATTEMPT_INVALID');
  END IF;

  RETURN jsonb_build_object('ok', TRUE);
END;
$$;

-- 9. Global LLM concurrency slot acquisition
CREATE OR REPLACE FUNCTION rpc_acquire_llm_slot(
  p_holder_id TEXT,
  p_now TEXT,
  p_expires_at TEXT,
  p_capacity INTEGER
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_slot_no INTEGER;
BEGIN
  INSERT INTO llm_slots(slot_no)
  SELECT generate_series(1, GREATEST(1, p_capacity))
  ON CONFLICT (slot_no) DO NOTHING;

  SELECT slot_no INTO v_slot_no
  FROM llm_slots
  WHERE slot_no <= p_capacity
    AND (holder_id IS NULL OR expires_at IS NULL OR expires_at < p_now)
  ORDER BY slot_no ASC
  LIMIT 1
  FOR UPDATE SKIP LOCKED;

  IF v_slot_no IS NULL THEN
    RETURN NULL;
  END IF;

  UPDATE llm_slots
  SET holder_id = p_holder_id, expires_at = p_expires_at
  WHERE slot_no = v_slot_no;

  RETURN v_slot_no;
END;
$$;

-- 10. Daily analysis budget consumption (Asia/Shanghai day)
CREATE OR REPLACE FUNCTION rpc_consume_daily_budget(
  p_day TEXT,
  p_now TEXT,
  p_limit INTEGER
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_updated INTEGER;
BEGIN
  IF p_limit <= 0 THEN
    RETURN FALSE;
  END IF;
  INSERT INTO llm_usage_daily(day, updated_at)
  VALUES (p_day, p_now)
  ON CONFLICT (day) DO NOTHING;

  UPDATE llm_usage_daily
  SET analyses_started = analyses_started + 1, updated_at = p_now
  WHERE day = p_day AND analyses_started < p_limit;

  GET DIAGNOSTICS v_updated = ROW_COUNT;
  RETURN v_updated = 1;
END;
$$;

-- 11. Mark analysis completed
CREATE OR REPLACE FUNCTION rpc_mark_analysis_completed(
  p_day TEXT,
  p_now TEXT
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO llm_usage_daily(day, updated_at)
  VALUES (p_day, p_now)
  ON CONFLICT (day) DO NOTHING;

  UPDATE llm_usage_daily
  SET analyses_completed = analyses_completed + 1, updated_at = p_now
  WHERE day = p_day;
END;
$$;

-- 12. Record LLM token usage
CREATE OR REPLACE FUNCTION rpc_record_llm_usage(
  p_day TEXT,
  p_now TEXT,
  p_prompt_tokens INTEGER,
  p_completion_tokens INTEGER
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO llm_usage_daily(day, updated_at)
  VALUES (p_day, p_now)
  ON CONFLICT (day) DO NOTHING;

  UPDATE llm_usage_daily
  SET model_calls = model_calls + 1,
      prompt_tokens = prompt_tokens + GREATEST(0, COALESCE(p_prompt_tokens, 0)),
      completion_tokens = completion_tokens + GREATEST(0, COALESCE(p_completion_tokens, 0)),
      updated_at = p_now
  WHERE day = p_day;
END;
$$;

-- 13. Atomic shop purchase (energy / streak_shield)
CREATE OR REPLACE FUNCTION rpc_purchase_item(
  p_user_id TEXT,
  p_item_key TEXT,
  p_qty INTEGER,
  p_today TEXT,
  p_yesterday TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_prof profiles%ROWTYPE;
  v_energy INTEGER;
  v_shields INTEGER;
  v_amethysts INTEGER;
  v_missing INTEGER;
  v_cost INTEGER;
  v_energy_max CONSTANT INTEGER := 5;
  v_shield_max CONSTANT INTEGER := 2;
  v_energy_price CONSTANT INTEGER := 1;
  v_shield_price CONSTANT INTEGER := 5;
BEGIN
  IF p_qty IS NULL OR p_qty < 1 THEN
    RETURN jsonb_build_object('ok', FALSE, 'error', '购买数量必须大于 0。');
  END IF;

  INSERT INTO profiles(
    id, nickname, current_streak, longest_streak, streak_freeze_left,
    xp_agility, xp_structure, xp_composure, quota_reset_date,
    amethysts, energy, energy_reset_date, ability_reward_level,
    streak_protected_date, practice_language
  ) VALUES (
    p_user_id, '即席练习者', 0, 0, 1,
    0, 0, 0, p_today,
    5, v_energy_max, p_today, 1,
    NULL, 'zh'
  ) ON CONFLICT (id) DO NOTHING;

  SELECT * INTO v_prof FROM profiles WHERE id = p_user_id FOR UPDATE;
  v_energy := COALESCE(v_prof.energy, v_energy_max);
  IF v_prof.energy_reset_date IS DISTINCT FROM p_today THEN
    v_energy := v_energy_max;
    UPDATE profiles SET energy = v_energy, energy_reset_date = p_today WHERE id = p_user_id;
  END IF;
  v_shields := GREATEST(0, LEAST(v_shield_max, COALESCE(v_prof.streak_freeze_left, 0)));
  v_amethysts := COALESCE(v_prof.amethysts, 5);

  IF p_item_key = 'energy' THEN
    v_missing := v_energy_max - v_energy;
    IF v_missing <= 0 THEN
      RETURN jsonb_build_object('ok', FALSE, 'error', '当前能量值已满（5/5），无需购买。');
    END IF;
    IF p_qty > v_missing THEN
      RETURN jsonb_build_object('ok', FALSE, 'error', format('最多还可补充 %s 点能量值。', v_missing));
    END IF;
    v_cost := p_qty * v_energy_price;
    IF v_amethysts < v_cost THEN
      RETURN jsonb_build_object('ok', FALSE, 'error', format('紫水晶不足：需要 %s 枚，当前拥有 %s 枚。', v_cost, v_amethysts));
    END IF;
    UPDATE profiles SET amethysts = v_amethysts - v_cost, energy = v_energy + p_qty WHERE id = p_user_id;
  ELSIF p_item_key = 'streak_shield' THEN
    v_missing := v_shield_max - v_shields;
    IF v_missing <= 0 THEN
      RETURN jsonb_build_object('ok', FALSE, 'error', '免断签盾牌已达持有上限（2/2）。');
    END IF;
    IF p_qty > v_missing THEN
      RETURN jsonb_build_object('ok', FALSE, 'error', format('最多还可购买 %s 个免断签盾牌。', v_missing));
    END IF;
    v_cost := p_qty * v_shield_price;
    IF v_amethysts < v_cost THEN
      RETURN jsonb_build_object('ok', FALSE, 'error', format('紫水晶不足：需要 %s 枚，当前拥有 %s 枚。', v_cost, v_amethysts));
    END IF;
    UPDATE profiles SET amethysts = v_amethysts - v_cost, streak_freeze_left = v_shields + p_qty WHERE id = p_user_id;
  ELSE
    RETURN jsonb_build_object('ok', FALSE, 'error', format('未知道具类型：%s', p_item_key));
  END IF;

  RETURN jsonb_build_object('ok', TRUE, 'cost', v_cost);
END;
$$;

-- 14. Admin account state transitions (approve / reject / disable / enable)
CREATE OR REPLACE FUNCTION rpc_admin_account_action(
  p_action TEXT,
  p_account_id TEXT,
  p_now TEXT
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_acct accounts%ROWTYPE;
  v_seat_no INTEGER;
BEGIN
  SELECT * INTO v_acct FROM accounts WHERE id = p_account_id FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', FALSE, 'code', 'ACCOUNT_NOT_FOUND');
  END IF;

  IF p_action = 'approve' THEN
    IF v_acct.status <> 'pending_review' THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'NOT_PENDING');
    END IF;
    UPDATE accounts SET status = 'active' WHERE id = p_account_id;
    INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
    VALUES (p_account_id, 'admin_approve', NULL, '{}', p_now);
    RETURN jsonb_build_object('ok', TRUE);
  ELSIF p_action = 'reject' THEN
    IF v_acct.status <> 'pending_review' THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'NOT_PENDING');
    END IF;
    UPDATE accounts SET status = 'disabled' WHERE id = p_account_id;
    UPDATE trial_seats SET account_id = NULL, assigned_at = NULL WHERE account_id = p_account_id;
    UPDATE auth_sessions SET revoked_at = p_now WHERE account_id = p_account_id AND revoked_at IS NULL;
    INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
    VALUES (p_account_id, 'admin_reject', NULL, '{}', p_now);
    RETURN jsonb_build_object('ok', TRUE);
  ELSIF p_action = 'disable' THEN
    IF v_acct.role = 'admin' THEN
      RETURN jsonb_build_object('ok', FALSE, 'code', 'CANNOT_DISABLE_ADMIN');
    END IF;
    IF v_acct.status <> 'disabled' THEN
      UPDATE accounts SET status = 'disabled' WHERE id = p_account_id;
      UPDATE trial_seats SET account_id = NULL, assigned_at = NULL WHERE account_id = p_account_id;
      UPDATE auth_sessions SET revoked_at = p_now WHERE account_id = p_account_id AND revoked_at IS NULL;
      INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
      VALUES (p_account_id, 'admin_disable', NULL, '{}', p_now);
    END IF;
    RETURN jsonb_build_object('ok', TRUE);
  ELSIF p_action = 'enable' THEN
    IF v_acct.role = 'admin' THEN
      RETURN jsonb_build_object('ok', TRUE);
    END IF;
    IF v_acct.status = 'disabled' THEN
      SELECT seat_no INTO v_seat_no FROM trial_seats WHERE account_id = p_account_id LIMIT 1;
      IF v_seat_no IS NULL THEN
        SELECT seat_no INTO v_seat_no
        FROM trial_seats
        WHERE account_id IS NULL
        ORDER BY seat_no ASC
        LIMIT 1
        FOR UPDATE SKIP LOCKED;
        IF v_seat_no IS NULL THEN
          RETURN jsonb_build_object('ok', FALSE, 'code', 'SEAT_FULL');
        END IF;
        UPDATE trial_seats SET account_id = p_account_id, assigned_at = p_now WHERE seat_no = v_seat_no;
      END IF;
      UPDATE accounts SET status = 'active', signup_device_hash = NULL WHERE id = p_account_id;
      INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
      VALUES (p_account_id, 'admin_enable', NULL, '{}', p_now);
    END IF;
    RETURN jsonb_build_object('ok', TRUE);
  END IF;

  RETURN jsonb_build_object('ok', FALSE, 'code', 'ACCOUNT_NOT_FOUND');
END;
$$;

-- 15. Ensure ADMIN_JZ exists with fixed Z gesture (does NOT consume a trial seat)
CREATE OR REPLACE FUNCTION rpc_ensure_admin_jz(
  p_account_id TEXT,
  p_username TEXT,
  p_email TEXT,
  p_gesture_hash TEXT,
  p_gesture_salt TEXT,
  p_now TEXT,
  p_today TEXT,
  p_is_production BOOLEAN
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_acct accounts%ROWTYPE;
  v_was_legacy BOOLEAN := FALSE;
  v_target_id TEXT;
  v_flags JSONB;
  v_kind TEXT;
BEGIN
  SELECT * INTO v_acct FROM accounts WHERE username = p_username LIMIT 1 FOR UPDATE;
  IF NOT FOUND THEN
    SELECT * INTO v_acct FROM accounts WHERE username = 'ADMIN' AND role = 'admin' LIMIT 1 FOR UPDATE;
    v_was_legacy := FOUND;
  END IF;

  IF v_acct.id IS NOT NULL THEN
    v_target_id := v_acct.id;
    UPDATE accounts
    SET username = p_username,
        role = 'admin',
        status = 'active',
        gesture_hash = p_gesture_hash,
        gesture_salt = p_gesture_salt,
        gesture_updated_at = p_now
    WHERE id = v_target_id;
    v_kind := CASE WHEN v_was_legacy THEN 'local_admin_migrated' ELSE 'admin_jz_gesture_refresh' END;
  ELSE
    v_target_id := p_account_id;
    v_flags := CASE
      WHEN p_is_production THEN jsonb_build_object('prod_admin', TRUE)
      ELSE jsonb_build_object('local_admin', TRUE)
    END;
    INSERT INTO accounts(
      id, role, username, email, email_canonical, status,
      gesture_hash, gesture_salt, gesture_updated_at,
      signup_device_hash, signup_ip_hash, signup_ua_hash,
      flags, created_at
    ) VALUES (
      v_target_id, 'admin', p_username, p_email, lower(p_email), 'active',
      p_gesture_hash, p_gesture_salt, p_now,
      NULL, NULL, NULL,
      v_flags::text, p_now
    );
    INSERT INTO profiles(
      id, nickname, current_streak, longest_streak, streak_freeze_left,
      xp_agility, xp_structure, xp_composure, quota_reset_date,
      amethysts, energy, energy_reset_date, ability_reward_level,
      streak_protected_date, practice_language
    ) VALUES (
      v_target_id, '即席练习者', 0, 0, 1,
      0, 0, 0, p_today,
      5, 5, p_today, 1,
      NULL, 'zh'
    ) ON CONFLICT (id) DO NOTHING;
    v_kind := CASE WHEN p_is_production THEN 'prod_admin_bootstrap' ELSE 'local_admin_bootstrap' END;
  END IF;

  INSERT INTO audit_events(account_id, kind, ip_hash, meta, created_at)
  VALUES (
    v_target_id, v_kind, NULL,
    jsonb_build_object('username', p_username, 'gesture', 'fixed-z')::text,
    p_now
  );

  RETURN jsonb_build_object('ok', TRUE, 'account_id', v_target_id, 'kind', v_kind);
END;
$$;

-- 16. Record latency timing sample and keep latest 30 per (task_type, asr_engine)
CREATE OR REPLACE FUNCTION rpc_record_analysis_timing(
  p_id TEXT,
  p_task_type TEXT,
  p_asr_engine TEXT,
  p_audio_duration_s DOUBLE PRECISION,
  p_total_ms INTEGER
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO analysis_timings(id, task_type, asr_engine, audio_duration_s, total_ms)
  VALUES (p_id, p_task_type, p_asr_engine, p_audio_duration_s, p_total_ms);

  DELETE FROM analysis_timings
  WHERE task_type = p_task_type
    AND asr_engine = p_asr_engine
    AND id NOT IN (
      SELECT id FROM analysis_timings
      WHERE task_type = p_task_type AND asr_engine = p_asr_engine
      ORDER BY created_at DESC
      LIMIT 30
    );
END;
$$;

-- ------------------------------------------------------------
-- Lock down RPC execution privileges to service_role only
-- (Wrapped in exception handlers so SQL Editor works regardless of role setup)
-- ------------------------------------------------------------
DO $$
DECLARE
  v_fn TEXT;
  v_fns TEXT[] := ARRAY[
    'rpc_bump_rate_limit(TEXT, TEXT)',
    'rpc_record_login_failure(TEXT, TEXT, TEXT, INTEGER)',
    'rpc_issue_otp(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT)',
    'rpc_redeem_signup(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, BOOLEAN, TEXT, TEXT, TEXT, INTEGER)',
    'rpc_reset_gesture(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, INTEGER)',
    'rpc_expire_stale_pending(TEXT, TEXT)',
    'rpc_start_practice_attempt(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER)',
    'rpc_claim_attempt_step(TEXT, TEXT, TEXT, TEXT)',
    'rpc_acquire_llm_slot(TEXT, TEXT, TEXT, INTEGER)',
    'rpc_consume_daily_budget(TEXT, TEXT, INTEGER)',
    'rpc_mark_analysis_completed(TEXT, TEXT)',
    'rpc_record_llm_usage(TEXT, TEXT, INTEGER, INTEGER)',
    'rpc_purchase_item(TEXT, TEXT, INTEGER, TEXT, TEXT)',
    'rpc_admin_account_action(TEXT, TEXT, TEXT)',
    'rpc_ensure_admin_jz(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, BOOLEAN)',
    'rpc_record_analysis_timing(TEXT, TEXT, TEXT, DOUBLE PRECISION, INTEGER)'
  ];
BEGIN
  FOREACH v_fn IN ARRAY v_fns LOOP
    EXECUTE 'REVOKE ALL ON FUNCTION public.' || v_fn || ' FROM PUBLIC';
    BEGIN
      EXECUTE 'REVOKE ALL ON FUNCTION public.' || v_fn || ' FROM anon';
    EXCEPTION WHEN undefined_object THEN NULL;
    END;
    BEGIN
      EXECUTE 'REVOKE ALL ON FUNCTION public.' || v_fn || ' FROM authenticated';
    EXCEPTION WHEN undefined_object THEN NULL;
    END;
    BEGIN
      EXECUTE 'GRANT EXECUTE ON FUNCTION public.' || v_fn || ' TO service_role';
    EXCEPTION WHEN undefined_object THEN NULL;
    END;
  END LOOP;
END;
$$;
