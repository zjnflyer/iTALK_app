-- iTALK PG RPC Part 3/4: Functions 9-13 (LLM slots, daily budget, usage, shop)
-- Execute in EdgeOne SQL Editor after 002b_rpc_auth_practice.sql.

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
