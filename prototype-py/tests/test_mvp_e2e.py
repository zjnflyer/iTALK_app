"""End-to-end verification tests for iTALK Stage-1 Local Prototype.

Covers:
1. Acoustic DSP (VAD speech/silence segmentation, F0 estimation, silence-valley snapping, ffmpeg slicing)
2. Deterministic rules (filler word detection, pre-apology red card screening, M02 Levenshtein)
3. Full FastAPI HTTP lifecycle with REAL Chinese speech WAV -> live qwen3.8-omni-flash ->
   live deepseek-v4.1-flash -> real MP3 highlight & improve clips -> micro-reflection -> weekly report
"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from app import audio_dsp, curriculum, db, evaluator
from app.main import app


def _make_synthetic_cadence_wav(path: Path, segments_s: list[tuple[float, float]]) -> Path:
    """Create a 16kHz mono WAV with voiced harmonic bursts separated by silence."""
    sr = 16000
    total_s = max(e for _, e in segments_s) + 0.6
    n = int(sr * total_s)
    buf = [0] * n
    for s, e in segments_s:
        i0, i1 = int(s * sr), int(e * sr)
        phase = 0.0
        for i in range(i0, min(i1, n)):
            t = i / sr
            f0 = 165.0 + 25.0 * math.sin(2 * math.pi * 1.3 * t)
            phase += 2 * math.pi * f0 / sr
            val = 0.35 * math.sin(phase) + 0.15 * math.sin(2 * phase)
            buf[i] = int(max(-30000, min(30000, val * 30000)))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(buf)}h", *buf))
    return path


def _make_real_speech_wav(path: Path, text: str, culture_prefix: str = "zh") -> Path:
    """Synthesize real spoken WAV (Chinese or English) via Windows SAPI; fallback to synthetic."""
    safe_text = text.replace("'", "''")
    ps_script = f"""
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $synth.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -like '{culture_prefix}*' }} | Select-Object -First 1
if ($v) {{ $synth.SelectVoice($v.VoiceInfo.Name) }}
$synth.Rate = 0
$synth.SetOutputToWaveFile('{str(path)}')
$synth.Speak('{safe_text}')
$synth.Dispose()
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=25,
    )
    if proc.returncode == 0 and path.exists() and path.stat().st_size > 8000:
        return path
    return _make_synthetic_cadence_wav(path, [(0.4, 3.8), (4.6, 8.2), (9.1, 13.0)])


def _make_real_chinese_speech_wav(path: Path, text: str) -> Path:
    return _make_real_speech_wav(path, text, culture_prefix="zh")


def test_dsp_vad_f0_and_snapping(tmp_path: Path):
    wav = _make_synthetic_cadence_wav(tmp_path / "cadence.wav", [(0.5, 3.0), (4.0, 6.8), (7.8, 10.5)])
    ac = audio_dsp.analyze_acoustics(wav)
    assert ac["duration_ms"] >= 10500
    assert len(ac["speech_segments"]) >= 3
    assert ac["valid_pause_count"] >= 2
    assert 120.0 <= ac["f0_median_hz"] <= 240.0

    # Snap near a silence valley (3.5s is right between 3.0 and 4.0)
    s_ms, e_ms = audio_dsp.snap_clip_bounds(3650, 7950, ac["silence_segments"], ac["duration_ms"])
    assert 3300 <= s_ms <= 3750
    assert 7200 <= e_ms <= 8100

    out_mp3 = tmp_path / "slice.mp3"
    audio_dsp.slice_audio_clip(wav, s_ms, e_ms, out_mp3)
    assert out_mp3.exists() and out_mp3.stat().st_size > 2000


def test_rules_fillers_and_pre_apology():
    text = "不好意思我有点紧张，那个其实我们项目进度已经80%，然后核心卡点在支付联调。"
    f = evaluator.detect_fillers(text)
    assert f["filler_words_count"] >= 3
    assert "那个" in f["counts_map"] and "然后" in f["counts_map"]

    sents = [{"id": 1, "start_ms": 300, "end_ms": 5000, "text": text}]
    cands = evaluator.detect_pre_apology_candidates(sents)
    assert len(cands) == 1
    assert cands[0]["sentence_id"] == 1


def test_full_mvp_live_api_loop(tmp_path: Path):
    # Use isolated DB path inside tmp_path so tests never pollute dev state
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_italk.db"
    db.CLIPS_DIR = tmp_path / "clips"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        with TestClient(app) as client:
            # 1. Health & Bootstrap
            h = client.get("/api/health")
            assert h.status_code == 200
            h_json = h.json()
            assert h_json["status"] == "ok"
            assert h_json["models"]["omni"]["configured"] is True
            assert h_json["models"]["text"]["configured"] is True

            boot = client.get("/api/bootstrap")
            assert boot.status_code == 200
            b_json = boot.json()
            assert b_json["daily_combo"]["warmup"]["code"] in ("M01", "M24", "M02")
            assert len(b_json["studio"]["warmups"]) == 3
            assert len(b_json["studio"]["practices"]) == 5

            # 2. Warm-up M24 end-to-end
            warmup_wav = _make_real_chinese_speech_wav(
                tmp_path / "warmup_m24.wav",
                "上午十点，和研发团队对齐本周交付清单。下午三点，向老板同步项目进度与卡点。",
            )
            m24_payload = curriculum.get_warmup_payload("M24")
            with warmup_wav.open("rb") as f:
                w_resp = client.post(
                    "/api/warmup/analyze",
                    files={"audio": ("warmup.wav", f, "audio/wav")},
                    data={
                        "warmup_type": "M24",
                        "payload_json": json.dumps(m24_payload, ensure_ascii=False),
                        "events_json": "{}",
                    },
                )
            assert w_resp.status_code == 200, w_resp.text
            w_json = w_resp.json()
            assert w_json["passed"] is True
            assert w_json["badge_title"]
            print("\n[WARMUP M24]", w_json["badge_title"], "| transcript:", w_json["transcript"])

            # 3. Core Practice M07 with REAL Chinese speech containing pre-apology + fillers!
            practice_speech = (
                "不好意思我有点紧张，那个其实我们这个新项目吧，目前整体进度已经完成了百分之八十。"
                "然后呢，核心卡点是在支付接口联调这里，可能会影响周五的灰度发布。"
                "因此我建议今天下午由研发团队先协助确认支付接口的联调排期，确保我们本周五顺利上线。"
            )
            practice_wav = _make_real_chinese_speech_wav(tmp_path / "practice_m07.wav", practice_speech)
            m07_payload = curriculum.get_practice_payload("M07", seed=1)
            with practice_wav.open("rb") as f:
                p_resp = client.post(
                    "/api/practice/analyze",
                    files={"audio": ("practice.wav", f, "audio/wav")},
                    data={
                        "practice_type": "M07",
                        "payload_json": json.dumps(m07_payload, ensure_ascii=False),
                        "events_json": "{}",
                        "warmup_type": "M24",
                        "warmup_metrics_json": json.dumps(w_json["metrics"]),
                    },
                )
            assert p_resp.status_code == 200, p_resp.text
            p_json = p_resp.json()
            fb = p_json["ai_feedback"]
            print("\n[PRACTICE M07] transcript:", p_json["transcript"])
            print("[PRACTICE M07] scores:", fb["scores"])
            print("[PRACTICE M07] pre_apology:", fb["pre_apology_alert"])
            print("[PRACTICE M07] rewrite_demo:", fb["clips"]["improve"]["rewrite_demo"])
            print("[PRACTICE M07] clips:", p_json["highlight_clip_url"], p_json["improve_clip_url"])

            assert p_json["session_id"]
            assert len(p_json["transcript"]) >= 15
            assert fb["pre_apology_alert"]["triggered"] is True
            assert p_json["acoustic_summary"]["filler_words_count"] >= 1
            assert p_json["highlight_clip_url"] and p_json["improve_clip_url"]
            assert (db.CLIPS_DIR / Path(p_json["highlight_clip_url"]).name).exists()
            assert (db.CLIPS_DIR / Path(p_json["improve_clip_url"]).name).exists()
            assert p_json["profile"]["current_streak"] >= 1

            # 4. 20s Micro-Reflection persistence
            ref_resp = client.post(
                f"/api/sessions/{p_json['session_id']}/reflect",
                json={
                    "reflection_good": "方案和排期请求讲得非常清楚",
                    "reflection_next_focus": "戒除开场“不好意思我有点紧张”",
                },
            )
            assert ref_resp.status_code == 200
            assert ref_resp.json()["saved"] is True

            # 5. Weekly 5-minute Growth Report
            wk_resp = client.get("/api/weekly-report")
            assert wk_resp.status_code == 200
            wk_json = wk_resp.json()
            assert wk_json["session_count"] == 1
            assert wk_json["ai_weekly_advice"]
            assert wk_json["highlight_compare"]["latest"]["clip_url"]
            print("[WEEKLY ADVICE]", wk_json["ai_weekly_advice"])
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_english_rules_bilingual():
    en_text = (
        "Sorry, um, I am a little nervous and I didn't really prepare. "
        "Like, you know, basically our app is actually ready."
    )
    assert evaluator.detect_speech_language(en_text) == "en"
    f = evaluator.detect_fillers(en_text)
    assert f["filler_words_count"] >= 5
    for expected in ("um", "like", "you know", "basically", "actually"):
        assert expected in f["counts_map"]

    sents = [{"id": 1, "start_ms": 200, "end_ms": 4800, "text": en_text}]
    cands = evaluator.detect_pre_apology_candidates(sents)
    assert len(cands) == 1
    assert cands[0]["phrase"].lower() == "sorry"

    # Bilingual M02 tokenization handles English words cleanly
    toks = evaluator._tokenize_for_twister("Peter Piper picked a peck of pickled peppers.")
    assert len(toks) == 8
    assert toks[0] == "peter"


def test_english_live_api_loop(tmp_path: Path):
    """End-to-end verification with real synthesized English speech (M02 + M07 + clips + reflect)."""
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_en_italk.db"
    db.CLIPS_DIR = tmp_path / "clips_en"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        with TestClient(app) as client:
            # 1. English M02 Tongue Twister accuracy & rep counting
            en_twister_wav = _make_real_speech_wav(
                tmp_path / "en_m02.wav",
                "Peter Piper picked a peck of pickled peppers. Peter Piper picked a peck of pickled peppers.",
                culture_prefix="en",
            )
            m02_payload = {
                "code": "M02",
                "name": "Tongue Twister Focus",
                "text": "Peter Piper picked a peck of pickled peppers.",
                "target_reps": 2,
            }
            with en_twister_wav.open("rb") as f:
                w_resp = client.post(
                    "/api/warmup/analyze",
                    files={"audio": ("en_m02.wav", f, "audio/wav")},
                    data={
                        "warmup_type": "M02",
                        "payload_json": json.dumps(m02_payload),
                        "events_json": "{}",
                    },
                )
            assert w_resp.status_code == 200, w_resp.text
            w_json = w_resp.json()
            print("\n[EN WARMUP M02]", w_json["badge_title"], "|", w_json["highlight_metric"], "|", w_json["transcript"])
            assert w_json["metrics"]["accuracy_pct"] >= 90
            assert w_json["metrics"]["estimated_reps"] == 2

            # 2. English M07 Core Practice with fillers + pre-apology
            en_practice_text = (
                "Sorry, um, I am a little nervous and I did not really prepare for this. "
                "Like, right now our mobile app redesign is about eighty percent complete. "
                "Uh, the main blocker is, you know, the payment gateway integration, which could delay "
                "Friday's beta launch if we do not fix it soon. "
                "Therefore, today I need the backend team to confirm the API testing schedule by four PM "
                "so we can ship cleanly on Friday."
            )
            en_practice_wav = _make_real_speech_wav(
                tmp_path / "en_m07.wav", en_practice_text, culture_prefix="en"
            )
            m07_payload = {
                "code": "M07",
                "name": "Framework Challenge (WSN)",
                "framework": "What – So what – Now what",
                "title": "Elevator Update: Mobile App Redesign",
                "prompt": "Answer in 90s using What - So what - Now what.",
                "roadsigns": [
                    {"label": "1. What", "hint": "Current status"},
                    {"label": "2. So what", "hint": "Blocker & impact"},
                    {"label": "3. Now what", "hint": "Clear ask"},
                ],
            }
            with en_practice_wav.open("rb") as f:
                p_resp = client.post(
                    "/api/practice/analyze",
                    files={"audio": ("en_m07.wav", f, "audio/wav")},
                    data={
                        "practice_type": "M07",
                        "payload_json": json.dumps(m07_payload),
                        "events_json": "{}",
                    },
                )
            assert p_resp.status_code == 200, p_resp.text
            p_json = p_resp.json()
            ac = p_json["acoustic_summary"]
            fb = p_json["ai_feedback"]
            print("\n[EN PRACTICE M07] lang:", ac["language"], "| rate:", ac["speech_rate_cpm"], ac["speech_rate_unit"])
            print("[EN PRACTICE M07] fillers:", ac["filler_words_count"], ac["filler_details"])
            print("[EN PRACTICE M07] pre_apology:", fb["pre_apology_alert"])

            assert ac["language"] == "en"
            assert ac["speech_rate_unit"] == "词/分(WPM)"
            assert ac["filler_words_count"] >= 4
            assert fb["pre_apology_alert"]["triggered"] is True
            assert p_json["highlight_clip_url"] and p_json["improve_clip_url"]
            assert (db.CLIPS_DIR / Path(p_json["highlight_clip_url"]).name).exists()
            assert (db.CLIPS_DIR / Path(p_json["improve_clip_url"]).name).exists()
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_daily_combo_reroll_once_per_day(tmp_path: Path):
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_reroll.db"
    db.CLIPS_DIR = tmp_path / "clips_reroll"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        with TestClient(app) as client:
            boot1 = client.get("/api/bootstrap")
            assert boot1.status_code == 200
            b1 = boot1.json()
            assert b1["reroll_remaining"] == 1
            w1 = b1["daily_combo"]["warmup"]["code"]
            p1 = b1["daily_combo"]["practice"]["code"]

            r1 = client.post("/api/daily-combo/reroll")
            assert r1.status_code == 200, r1.text
            rj = r1.json()
            assert rj["reroll_remaining"] == 0
            assert rj["daily_combo"]["warmup"]["code"] != w1
            assert rj["daily_combo"]["practice"]["code"] != p1

            r2 = client.post("/api/daily-combo/reroll")
            assert r2.status_code == 409

            boot2 = client.get("/api/bootstrap")
            assert boot2.status_code == 200
            b2 = boot2.json()
            assert b2["reroll_remaining"] == 0
            assert b2["daily_combo"]["warmup"]["code"] == rj["daily_combo"]["warmup"]["code"]
            assert b2["daily_combo"]["practice"]["code"] == rj["daily_combo"]["practice"]["code"]
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_warmup_xp_achievements_and_latency_calibration(tmp_path: Path):
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_rewards.db"
    db.CLIPS_DIR = tmp_path / "clips_rewards"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        # 1. Warmup immediate XP award (M24 -> composure, M01 -> agility)
        w1 = db.award_warmup_xp("M24", 88)
        assert w1["gain"] >= 5
        assert w1["xp_gains"]["composure"] == w1["gain"]
        assert w1["profile"]["xp_composure"] == w1["gain"]

        w2 = db.award_warmup_xp("M01", 92)
        assert w2["xp_gains"]["agility"] == w2["gain"]
        assert w2["profile"]["xp_agility"] == w2["gain"]

        # 2. Practice + reflection milestone unlocking (no duplicates on re-check)
        saved = db.save_practice_session(
            practice_type="M07",
            prompt_payload={"title": "Test"},
            transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 4000, "text": "Hello"}],
            acoustic_summary={"duration_s": 4.0},
            ai_feedback={
                "scores": {"fluency": 88, "structure": 86, "presence": 90, "vocal_energy": 84},
                "pre_apology_alert": {"triggered": False},
            },
            highlight_clip_url=None,
            improve_clip_url=None,
            warmup_type="M24",
        )
        sid = saved["session_id"]
        newly, all_ach = db.evaluate_and_unlock_achievements(sid)
        keys = {a["key"] for a in newly}
        assert {"first_loop", "zero_apology", "high_score_85"}.issubset(keys)
        assert len(all_ach) == 5

        newly_again, _ = db.evaluate_and_unlock_achievements(sid)
        assert newly_again == []

        # 3. Latency model EWMA self-calibration
        base_model = db.get_latency_model("qwen3.8-omni-flash")
        assert base_model["practice"]["sample_count"] == 0
        for _ in range(4):
            db.record_analysis_timing(
                task_type="practice",
                asr_engine="qwen3.8-omni-flash",
                audio_duration_s=20.0,
                total_ms=16000,
            )
        calibrated = db.get_latency_model("qwen3.8-omni-flash")
        assert calibrated["practice"]["sample_count"] == 4
        assert calibrated["practice"]["scale_factor"] > 1.15
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips
