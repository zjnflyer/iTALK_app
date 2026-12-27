-- iTALK PG RPC Part 4/4: Functions 14-16 + service_role privilege lockdown
-- Execute LAST in EdgeOne SQL Editor after 002a, 002b, and 002c.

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
