-- iTALK PG RPC Part 2/4: Functions 5-8 (gesture reset, pending expiry, attempts)
-- Execute in EdgeOne SQL Editor after 002a_rpc_auth_signup.sql.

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
