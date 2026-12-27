-- iTALK PG RPC Part 1/4: Functions 1-4 (rate limit, login guard, OTP, signup)
-- Execute in EdgeOne SQL Editor after 001_init_pg.sql.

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
