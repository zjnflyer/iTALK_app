"""Test Mode backend utilities: speech synthesis, sandbox seeding, and zero-API UI previews.

All capabilities here are isolated from production user logic and default to the
dedicated `test-sandbox-user` account so testing never pollutes real user data.
"""

from __future__ import annotations

import array
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import audio_dsp, curriculum, db


def is_test_mode_allowed() -> bool:
    # Hard fail-safe: never allow the test workbench when deployed as production.
    if os.getenv("ITALK_ENV", "").strip().lower() == "production":
        return False
    val = os.getenv("ITALK_ALLOW_TEST_MODE", "0").strip().lower()
    return val not in ("0", "false", "no", "off")


def is_test_mode_default() -> bool:
    if not is_test_mode_allowed():
        return False
    val = os.getenv("ITALK_TEST_MODE", "0").strip().lower()
    return val in ("1", "true", "yes", "on")


def is_local_auto_login_enabled() -> bool:
    """Local sandbox only: skip the login gate and enter as ``test-sandbox-user``.

    Layered guard rails so a cloud deployment can never enable this:
    1. ``ITALK_ENV=production`` (hard fail-safe inside ``is_test_mode_allowed``);
    2. Test mode master switch ``ITALK_ALLOW_TEST_MODE=1`` must be on;
    3. PostgreSQL backend (``ITALK_DB_BACKEND=pg`` or EdgeOne PG env) forces off;
    4. Explicit opt-in ``ITALK_LOCAL_AUTO_LOGIN=1`` (default ``0``).
    """
    if not is_test_mode_allowed():
        return False
    if db.is_pg_backend():
        return False
    val = os.getenv("ITALK_LOCAL_AUTO_LOGIN", "0").strip().lower()
    return val in ("1", "true", "yes", "on")


def is_local_sandbox_admin_enabled() -> bool:
    """Local sandbox only: give the virtual ``test-sandbox-user`` the admin role.

    Lets a developer open ``/admin`` straight from the local sandbox (no
    ``ADMIN_JZ`` + ``ADMIN_TOKEN`` two-step).  The virtual account is never
    persisted to ``accounts`` and never consumes a trial seat.  Same layered
    guard rails as ``is_local_auto_login_enabled``: non-production, test mode
    on, non-PG backend, explicit ``ITALK_LOCAL_SANDBOX_ADMIN=1`` (default 0).
    """
    if not is_test_mode_allowed():
        return False
    if db.is_pg_backend():
        return False
    val = os.getenv("ITALK_LOCAL_SANDBOX_ADMIN", "0").strip().lower()
    return val in ("1", "true", "yes", "on")


def _make_cadence_samples(
    segments_s: list[tuple[float, float]],
    *,
    sr: int = audio_dsp.SAMPLE_RATE,
    f0_base: float = 172.0,
) -> array.array:
    total_s = max((e for _, e in segments_s), default=2.0) + 0.45
    n = int(sr * total_s)
    out = array.array("f", [0.0]) * n
    two_pi = 2.0 * math.pi
    inv_sr = 1.0 / float(sr)
    sin = math.sin
    for idx, (s, e) in enumerate(segments_s):
        i0 = max(0, int(s * sr))
        i1 = min(n, int(e * sr))
        if i1 <= i0:
            continue
        seg_len = i1 - i0
        env_n = min(int(sr * 0.02), seg_len // 4)
        mod_w = two_pi * (1.2 + idx * 0.15) * inv_sr
        phase = 0.0
        for k in range(seg_len):
            f0 = f0_base + 22.0 * sin(mod_w * k)
            phase += two_pi * f0 * inv_sr
            val = 0.34 * sin(phase) + 0.14 * sin(2.0 * phase) + 0.06 * sin(3.0 * phase)
            if env_n > 1:
                if k < env_n:
                    val *= k / float(env_n - 1)
                elif k >= seg_len - env_n:
                    val *= (seg_len - 1 - k) / float(env_n - 1)
            out[i0 + k] = val
    return out


def _samples_to_wav_bytes(samples: array.array, sr: int = audio_dsp.SAMPLE_RATE) -> bytes:
    with tempfile.TemporaryDirectory(prefix="italk_wav_") as td:
        out_path = Path(td) / "out.wav"
        audio_dsp._write_wav16k(out_path, samples, sr)
        return out_path.read_bytes()


def _sapi_synthesize_single(text: str, out_wav: Path, *, culture_prefix: str = "zh") -> bool:
    """Safely synthesize a single text segment via Windows SAPI using a UTF-8 temp file (zero shell injection)."""
    if sys.platform != "win32" or not text.strip():
        return False

    txt_file = out_wav.with_suffix(".txt")
    txt_file.write_text(text.strip(), encoding="utf-8")

    # Static PowerShell script reading strictly from environment variables
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$text = Get-Content -Raw -Encoding UTF8 $env:ITALK_TTS_TEXT_FILE; "
        "$prefix = $env:ITALK_TTS_CULTURE; "
        "$outPath = $env:ITALK_TTS_OUT_WAV; "
        "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$v = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like ($prefix + '*') } | Select-Object -First 1; "
        "if ($v) { $synth.SelectVoice($v.VoiceInfo.Name) }; "
        "$synth.Rate = 0; "
        "$synth.SetOutputToWaveFile($outPath); "
        "$synth.Speak($text); "
        "$synth.Dispose()"
    )
    env = os.environ.copy()
    env["ITALK_TTS_TEXT_FILE"] = str(txt_file)
    env["ITALK_TTS_CULTURE"] = "en" if culture_prefix == "en" else "zh"
    env["ITALK_TTS_OUT_WAV"] = str(out_wav)

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        return proc.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 4000
    except Exception:
        return False


def synthesize_speech_wav(
    text: str,
    *,
    lang: str = "zh",
    mode: str = "sapi",
    pause_ms: int = 0,
) -> tuple[bytes, str]:
    """Synthesize a 16kHz / 16-bit / Mono PCM WAV for end-to-end Test Mode verification.

    Returns (wav_bytes, engine_used).
    When `pause_ms > 0`, splits text on newlines or sentence punctuation and inserts
    exact silence gaps so VAD pause-detection tests (e.g. M24) are 100% deterministic.
    """
    clean_text = (text or "").strip()
    if not clean_text:
        clean_text = "今天的核心结论很明确，我们按计划稳步推进下一步工作。"
    norm_lang = "en" if str(lang).lower().startswith("en") else "zh"
    safe_pause_ms = max(0, min(2500, int(pause_ms or 0)))

    if mode != "cadence":
        with tempfile.TemporaryDirectory(prefix="italk_tts_") as td:
            td_path = Path(td)
            chunks_text: list[str]
            if safe_pause_ms > 0:
                raw_parts = [p.strip() for p in re.split(r"[\n。！？!?]+", clean_text) if p.strip()]
                chunks_text = raw_parts if len(raw_parts) > 1 else [clean_text]
            else:
                chunks_text = [clean_text]

            all_arrays: list[array.array] = []
            sapi_ok = True
            silence_gap = array.array("f", [0.0]) * int(audio_dsp.SAMPLE_RATE * safe_pause_ms / 1000.0)
            lead_pad = array.array("f", [0.0]) * int(audio_dsp.SAMPLE_RATE * 0.25)

            for idx, part in enumerate(chunks_text):
                raw_wav = td_path / f"seg_{idx}.wav"
                norm_wav = td_path / f"seg_{idx}_16k.wav"
                if not _sapi_synthesize_single(part, raw_wav, culture_prefix=norm_lang):
                    sapi_ok = False
                    break
                audio_dsp.convert_to_wav16k(raw_wav, norm_wav)
                samples, _ = audio_dsp.load_wav_mono(norm_wav)
                if idx == 0:
                    all_arrays.append(lead_pad)
                all_arrays.append(samples)
                if safe_pause_ms > 0 and idx < len(chunks_text) - 1:
                    all_arrays.append(silence_gap)
            if sapi_ok and all_arrays:
                all_arrays.append(lead_pad)
                merged = array.array("f")
                for arr in all_arrays:
                    merged.extend(arr)
                return _samples_to_wav_bytes(merged), f"windows-sapi-{norm_lang}"

    # Deterministic cadence fallback (works on all OSes and when mode == 'cadence')
    gap_s = max(0.75, safe_pause_ms / 1000.0) if safe_pause_ms > 0 else 0.85
    segs = [
        (0.35, 2.75),
        (2.75 + gap_s, 5.55 + gap_s),
        (5.55 + 2 * gap_s, 8.25 + 2 * gap_s),
    ]
    samples = _make_cadence_samples(segs)
    return _samples_to_wav_bytes(samples), "synthetic-cadence-dsp"


def ensure_demo_clip(filename: str, *, duration_s: float = 2.6, f0_base: float = 175.0) -> str:
    """Create a lightweight real playable 16kHz WAV clip inside CLIPS_DIR for sandbox presets/previews."""
    db.ensure_dirs()
    out_path = db.CLIPS_DIR / filename
    if not out_path.exists():
        half = max(0.8, duration_s * 0.45)
        samples = _make_cadence_samples([(0.15, 0.15 + half), (0.35 + half, duration_s)], f0_base=f0_base)
        audio_dsp._write_wav16k(out_path, samples, audio_dsp.SAMPLE_RATE)
    return f"/api/clips/{filename}"


def _insert_seeded_session(
    *,
    user_id: str,
    session_date: str,
    warmup_type: str,
    practice_type: str,
    item_id: str,
    scores: dict[str, int],
    pre_apology: bool,
    reflection_good: str,
    reflection_next_focus: str,
    clip_suffix: str,
    summary_title: str = "",
) -> str:
    sid = str(uuid.uuid4())
    payload = curriculum.build_practice_payload(practice_type, item_id=item_id)
    hi_url = ensure_demo_clip(f"test_hi_{clip_suffix}.wav", duration_s=3.4, f0_base=188.0)
    imp_url = ensure_demo_clip(f"test_imp_{clip_suffix}.wav", duration_s=2.8, f0_base=164.0)

    sentences = [
        {"id": 1, "start_ms": 300, "end_ms": 3100, "start_s": 0.3, "end_s": 3.1, "text": "先说核心结论：本阶段交付已经达到预期目标。"},
        {"id": 2, "start_ms": 3900, "end_ms": 7400, "start_s": 3.9, "end_s": 7.4, "text": "关键价值在于它直接降低了团队每周三小时的同步成本。"},
        {"id": 3, "start_ms": 8200, "end_ms": 11500, "start_s": 8.2, "end_s": 11.5, "text": "接下来建议今天下午先对齐接口排期，周五按时上线。"},
    ]
    acoustic_summary = {
        "language": "zh",
        "duration_s": 12.1,
        "effective_speech_s": 9.8,
        "word_count": 68,
        "speech_rate_cpm": 208,
        "speech_rate_unit": "字/分",
        "valid_pause_count": 2,
        "valid_pause_ratio": 0.13,
        "f0_median_hz": 182.4,
        "f0_iqr_hz": 31.2,
        "pitch_variation_level": "balanced",
        "rms_cv": 0.34,
        "filler_words_count": 1 if pre_apology else 0,
        "filler_details": ["那个(1)"] if pre_apology else [],
        "asr_engine": "test-sandbox-seed",
        "omni_vocal_diag": {
            "tone_energy_score": scores["vocal_energy"],
            "sincerity_note": "声音沉稳自然，关键句停顿留白恰当。",
            "pace_feel": "适中",
            "pitch_impression": "有起伏",
        },
    }
    ai_feedback = {
        "scores": scores,
        "summary_title": summary_title or "项目交付与排期汇报",
        "overall_summary": "结论先行清晰利落，句尾停顿让整段表达很有掌控感。",
        "pre_apology_alert": {
            "triggered": pre_apology,
            "sentence_id": 1 if pre_apology else None,
            "phrase": "不好意思我有点紧张" if pre_apology else "",
            "feedback": "开场避免预先道歉，直接抛出核心观点气场更稳。" if pre_apology else "",
        },
        "structure_check": {
            "bluf_first_10s": not pre_apology,
            "covered_parts": [r["label"] for r in (payload.get("roadsigns") or [])],
            "missing_parts": [],
            "comment": "三段结构清晰完整，收尾行动请求明确。",
        },
        "special_mode_check": {
            "passed": True,
            "note": "切题直接，节奏稳健。",
        },
        "clips": {
            "highlight": {
                "sentence_ids": [2],
                "start_ms": 3800,
                "end_ms": 7550,
                "duration_s": 3.8,
                "text": sentences[1]["text"],
                "reason": "用具体收益切中重点，语速稳且零填充词。",
                "clip_url": hi_url,
            },
            "improve": {
                "sentence_ids": [1],
                "start_ms": 220,
                "end_ms": 3220,
                "duration_s": 3.0,
                "text": sentences[0]["text"],
                "issue": "开场可以更干脆地给出具体进度数字。",
                "rewrite_demo": "先说结论：核心模块已完成 85%，周五具备灰度上线条件。",
                "clip_url": imp_url,
            },
        },
    }

    with db.get_conn() as conn:
        db._ensure_profile(conn, user_id)
        conn.execute(
            """
            INSERT INTO practice_sessions (
              id, user_id, session_date, warmup_type, warmup_metrics,
              practice_type, prompt_payload, transcript_segments, acoustic_summary,
              ai_feedback, highlight_clip_url, improve_clip_url,
              reflection_good, reflection_next_focus
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                user_id,
                session_date,
                warmup_type,
                json.dumps({"duration_s": 18.0, "seeded": True}, ensure_ascii=False),
                practice_type,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(sentences, ensure_ascii=False),
                json.dumps(acoustic_summary, ensure_ascii=False),
                json.dumps(ai_feedback, ensure_ascii=False),
                hi_url,
                imp_url,
                reflection_good,
                reflection_next_focus,
            ),
        )
        conn.commit()
    return sid


def seed_sandbox_preset(
    preset: str,
    *,
    user_id: str = db.TEST_SANDBOX_USER_ID,
) -> dict[str, Any]:
    """Reset `user_id` and seed a specific realistic scenario for rapid UI & milestone testing."""
    db.reset_local_data(user_id, clear_timings=False)
    today = date.today()
    today_str = today.isoformat()
    uid_tag = uuid.uuid4().hex[:6]

    if preset == "fresh":
        return {"preset": preset, "summary": db.get_user_stats_summary(user_id)}

    if preset == "completed_today":
        sid = _insert_seeded_session(
            user_id=user_id,
            session_date=today_str,
            warmup_type="M24",
            practice_type="M07",
            item_id="m07-wsn",
            scores={"fluency": 88, "structure": 86, "presence": 91, "vocal_energy": 85},
            pre_apology=False,
            reflection_good="结论先行很干脆",
            reflection_next_focus="句尾再多留半秒停顿",
            clip_suffix=f"today_{uid_tag}",
        )
        with db.get_conn() as conn:
            conn.execute(
                """
                UPDATE profiles
                SET current_streak = 1, longest_streak = 1, streak_freeze_left = 1,
                    streak_protected_date = NULL,
                    xp_agility = 24, xp_structure = 32, xp_composure = 28,
                    last_practice_date = ?, daily_quota_used = 1, quota_reset_date = ?,
                    amethysts = 5, energy = 0, energy_reset_date = ?, ability_reward_level = 1
                WHERE id = ?
                """,
                (today_str, today_str, today_str, user_id),
            )
            conn.commit()
        db.evaluate_and_unlock_achievements(sid, user_id=user_id)
        return {"preset": preset, "summary": db.get_user_stats_summary(user_id)}

    if preset in ("streak_2_ready", "streak_6_ready"):
        days = 2 if preset == "streak_2_ready" else 6
        yesterday = today - timedelta(days=1)
        last_sid = ""
        for offset in range(days, 0, -1):
            d_str = (today - timedelta(days=offset)).isoformat()
            last_sid = _insert_seeded_session(
                user_id=user_id,
                session_date=d_str,
                warmup_type="M01",
                practice_type="M06" if offset % 2 == 0 else "M07",
                item_id="m06-1" if offset % 2 == 0 else "m07-wsn",
                scores={"fluency": 82, "structure": 80, "presence": 86, "vocal_energy": 81},
                pre_apology=False,
                reflection_good="切题干脆",
                reflection_next_focus="减少“然后”",
                clip_suffix=f"s{days}_{offset}_{uid_tag}",
            )
        xp_a, xp_s, xp_c = days * 18, days * 20, days * 17
        ab_meta = db.compute_ability_metrics(xp_a, xp_s, xp_c)
        seed_amethysts = db.AMETHYST_START_GIFT + max(0, ab_meta["ability_int"] - 1) * db.AMETHYST_LEVEL_UP_REWARD
        with db.get_conn() as conn:
            conn.execute(
                """
                UPDATE profiles
                SET current_streak = ?, longest_streak = ?, streak_freeze_left = 1,
                    streak_protected_date = NULL,
                    xp_agility = ?, xp_structure = ?, xp_composure = ?,
                    last_practice_date = ?, daily_quota_used = 0, quota_reset_date = ?,
                    amethysts = ?, energy = 5, energy_reset_date = ?, ability_reward_level = ?
                WHERE id = ?
                """,
                (
                    days,
                    days,
                    xp_a,
                    xp_s,
                    xp_c,
                    yesterday.isoformat(),
                    today_str,
                    seed_amethysts,
                    today_str,
                    ab_meta["ability_int"],
                    user_id,
                ),
            )
            conn.commit()
        if last_sid:
            db.evaluate_and_unlock_achievements(last_sid, user_id=user_id)
        return {"preset": preset, "summary": db.get_user_stats_summary(user_id)}

    if preset == "weekly_rich":
        week_start = today - timedelta(days=today.weekday())
        # Build up to 3 distinct dates within the current week up to today
        offsets = sorted({0, max(0, today.weekday() // 2), today.weekday()})
        configs = [
            ("M01", "M06", "m06-1", {"fluency": 71, "structure": 73, "presence": 65, "vocal_energy": 74}, True, "故事细节真实", "戒除开场道歉", "本阶段交付达标汇报"),
            ("M24", "M10", "m10-1", {"fluency": 81, "structure": 80, "presence": 85, "vocal_energy": 82}, False, "突发词用比喻接得很顺", "结尾更果断", "降低团队同步成本"),
            ("M02", "M07", "m07-wsn", {"fluency": 89, "structure": 88, "presence": 92, "vocal_energy": 87}, False, "WSN 三段清晰且零填充词", "保持句尾吐气停顿", "接口排期按时上线"),
        ]
        # Ensure we always seed at least 3 sessions even on Mondays
        dates_to_seed = [
            (week_start + timedelta(days=offsets[min(i, len(offsets) - 1)])).isoformat()
            for i in range(3)
        ]
        last_sid = ""
        for idx, (d_str, cfg) in enumerate(zip(dates_to_seed, configs)):
            w_t, p_t, item_id, sc, pre_ap, good, focus, sum_title = cfg
            last_sid = _insert_seeded_session(
                user_id=user_id,
                session_date=d_str,
                warmup_type=w_t,
                practice_type=p_t,
                item_id=item_id,
                scores=sc,
                pre_apology=pre_ap,
                reflection_good=good,
                reflection_next_focus=focus,
                clip_suffix=f"wk{idx}_{uid_tag}",
                summary_title=sum_title,
            )
        with db.get_conn() as conn:
            conn.execute(
                """
                UPDATE profiles
                SET current_streak = 3, longest_streak = 3, streak_freeze_left = 1,
                    streak_protected_date = NULL,
                    xp_agility = 78, xp_structure = 86, xp_composure = 72,
                    last_practice_date = ?, daily_quota_used = 1, quota_reset_date = ?,
                    amethysts = 5, energy = 5, energy_reset_date = ?, ability_reward_level = 1
                WHERE id = ?
                """,
                (today_str, today_str, today_str, user_id),
            )
            conn.commit()
        if last_sid:
            db.evaluate_and_unlock_achievements(last_sid, user_id=user_id)
        return {"preset": preset, "summary": db.get_user_stats_summary(user_id)}

    raise ValueError(f"未知沙盒预设: {preset}")


def build_mock_preview(
    kind: str,
    *,
    warmup_payload: dict[str, Any] | None = None,
    practice_payload: dict[str, Any] | None = None,
    user_id: str = db.TEST_SANDBOX_USER_ID,
) -> dict[str, Any]:
    """Build zero-API-cost realistic UI preview payloads with real playable demo WAV slices."""
    profile = db.get_profile(user_id)
    hi_url = ensure_demo_clip("preview_hi_demo.wav", duration_s=3.6, f0_base=190.0)
    imp_url = ensure_demo_clip("preview_imp_demo.wav", duration_s=2.9, f0_base=160.0)

    if kind == "warmup_reward":
        w = warmup_payload or curriculum.build_warmup_payload("M02")
        code = (w.get("code") or "M02").upper()
        is_m24 = code == "M24"
        return {
            "warmup_type": code,
            "passed": True,
            "score": 92,
            "badge_title": (
                "呼吸节奏稳健！成功用句尾停顿取代了废话"
                if is_m24
                else "咬字清晰度 96%，口腔与专注力已激活！"
                if code == "M02"
                else "大脑审查已下线！平均反应 0.58s"
            ),
            "highlight_metric": (
                "3 次清晰停顿 · 填充词 0 次"
                if is_m24
                else "清晰度 96% · 约完成 3 遍"
                if code == "M02"
                else "平均反应 580ms · 状态已激活"
            ),
            "detail": "（测试模式零成本 UI 预览）状态已激活，点击下方按钮即可直接验证进入 90 秒实战。",
            "transcript": w.get("text") or "测试模式热身转写预览文本。",
            "asr_engine": "mock-ui-preview",
            "gain": 8,
            "dimension_label": "控场稳健" if is_m24 else "临场敏捷",
            "xp_gains": {"agility": 0 if is_m24 else 8, "structure": 0, "composure": 8 if is_m24 else 0},
            "metrics": {"duration_s": 14.2, "preview": True},
            "profile": profile,
        }

    is_redcard = kind == "feedback_redcard"
    pr = practice_payload or curriculum.build_practice_payload("M07")
    sentences = (
        [
            {"id": 1, "start_ms": 300, "end_ms": 3400, "start_s": 0.3, "end_s": 3.4, "text": "不好意思我有点紧张，那个其实我们这个新项目吧，目前进度大概百分之八十。"},
            {"id": 2, "start_ms": 4200, "end_ms": 8100, "start_s": 4.2, "end_s": 8.1, "text": "核心卡点在于支付接口联调，这会直接决定我们周五能不能顺利开启灰度。"},
            {"id": 3, "start_ms": 8900, "end_ms": 12400, "start_s": 8.9, "end_s": 12.4, "text": "然后接下来我希望研发团队今天下午三点前确认联调排期，保证准时交付。"},
        ]
        if is_redcard
        else [
            {"id": 1, "start_ms": 350, "end_ms": 3200, "start_s": 0.35, "end_s": 3.2, "text": "先说结论：新版项目目前已稳定推进到百分之八十五，核心功能全部跑通。"},
            {"id": 2, "start_ms": 4100, "end_ms": 7900, "start_s": 4.1, "end_s": 7.9, "text": "之所以关键，是因为支付链路的稳定性直接关系到周五灰度用户的留存体验。"},
            {"id": 3, "start_ms": 8800, "end_ms": 12200, "start_s": 8.8, "end_s": 12.2, "text": "下一步我需要后端团队今天下午三点前锁定联调窗口，我们明早同步验收结果。"},
        ]
    )
    transcript = "".join(s["text"] for s in sentences)
    return {
        "session_id": f"mock-preview-{uuid.uuid4().hex[:8]}",
        "is_mock_preview": True,
        "practice_type": pr.get("code", "M07"),
        "transcript": transcript,
        "sentences": sentences,
        "acoustic_summary": {
            "language": "zh",
            "duration_s": 12.8,
            "effective_speech_s": 10.4,
            "word_count": 94,
            "speech_rate_cpm": 212,
            "speech_rate_unit": "字/分",
            "valid_pause_count": 2,
            "valid_pause_ratio": 0.14,
            "f0_median_hz": 186.5,
            "f0_iqr_hz": 32.8,
            "pitch_variation_level": "high_tense" if is_redcard else "balanced",
            "rms_cv": 0.36,
            "filler_words_count": 3 if is_redcard else 0,
            "filler_details": ["那个(1)", "其实(1)", "然后(1)"] if is_redcard else [],
            "asr_engine": "mock-ui-preview",
            "omni_vocal_diag": {
                "tone_energy_score": 76 if is_redcard else 89,
                "sincerity_note": "开场略显急促，但进入中段问题拆解后明显沉稳下来。" if is_redcard else "语调有清晰重音起伏，听起来真诚且有掌控力。",
                "pace_feel": "适中",
                "pitch_impression": "开场偏紧" if is_redcard else "有起伏",
            },
        },
        "ai_feedback": {
            "scores": {
                "fluency": 74 if is_redcard else 91,
                "structure": 82 if is_redcard else 89,
                "presence": 64 if is_redcard else 93,
                "vocal_energy": 78 if is_redcard else 88,
            },
            "summary_title": "新项目联调卡点同步" if is_redcard else "新版项目进度汇报",
            "overall_summary": (
                "中后段逻辑清晰、行动请求明确；只要去掉开场预先道歉和两处口头禅，气场会立刻上一个台阶。"
                if is_redcard
                else "非常稳健的结论先行表达！三段结构均衡，句尾留白让听众毫不费力跟上你的思路。"
            ),
            "pre_apology_alert": {
                "triggered": is_redcard,
                "sentence_id": 1 if is_redcard else None,
                "phrase": "不好意思我有点紧张" if is_redcard else "",
                "feedback": "开场前 15 秒的预先道歉会把听众注意力拉向你的紧张感，试着深吸一口气直接抛结论。" if is_redcard else "",
            },
            "structure_check": {
                "bluf_first_10s": not is_redcard,
                "covered_parts": [r["label"] for r in (pr.get("roadsigns") or [])],
                "missing_parts": [],
                "comment": "三段路标均有覆盖，行动请求落地清晰。",
            },
            "special_mode_check": {
                "passed": True,
                "note": f"（测试模式 UI 预览 · {pr.get('code', 'M07')}）已覆盖核心任务要求。",
            },
            "clips": {
                "highlight": {
                    "sentence_ids": [2],
                    "start_ms": 4080,
                    "end_ms": 8220,
                    "duration_s": 4.1,
                    "text": sentences[1]["text"],
                    "reason": "一句直指核心影响与业务后果，声音沉稳有力。",
                    "clip_url": hi_url,
                },
                "improve": {
                    "sentence_ids": [1],
                    "start_ms": 200,
                    "end_ms": 3520,
                    "duration_s": 3.3,
                    "text": sentences[0]["text"],
                    "issue": "开场出现预先道歉与“那个/其实”缓冲词，削弱了第一印象的笃定感。" if is_redcard else "开场进度数字可配合 1 秒停顿强调，让重点更突出。",
                    "rewrite_demo": "先说结论：新项目目前已完成百分之八十，接下来我重点同步唯一卡点与今天需要的支持。",
                    "clip_url": imp_url,
                },
            },
            "model_meta": {
                "asr_engine": "mock-ui-preview",
                "text_engine": "mock-ui-preview",
            },
        },
        "highlight_clip_url": hi_url,
        "improve_clip_url": imp_url,
        "xp_gains": {"agility": 18, "structure": 24, "composure": 16},
        "profile": profile,
        "elapsed_ms": 0,
        "rule_diagnostics": {
            "timestamp_source": "mock",
            "pre_apology_candidates": (
                [{"sentence_id": 1, "phrase": "不好意思", "text": sentences[0]["text"]}] if is_redcard else []
            ),
            "baseline_fluency": 74 if is_redcard else 91,
            "baseline_vocal": 78 if is_redcard else 88,
            "vad_speech_segments_count": 3,
            "vad_pause_gaps_count": 2,
            "events_received": {"mock_preview": kind},
        },
    }
