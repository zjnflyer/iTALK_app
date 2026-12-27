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
import shutil
import struct
import subprocess
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from app import audio_dsp, curriculum, db, evaluator
from app.main import app
from tests.qa_helpers import login_cookie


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
    """Synthesize real spoken WAV via Windows SAPI or macOS `say`; fallback to synthetic."""
    safe_text = text.replace("'", "''")
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell:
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
        try:
            proc = subprocess.run(
                [powershell, "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=25,
            )
            if proc.returncode == 0 and path.exists() and path.stat().st_size > 8000:
                return path
        except (OSError, subprocess.TimeoutExpired):
            pass

    # macOS has no PowerShell/SAPI by default; use the built-in `say` voice so
    # the live-API tests can still exercise real speech on this platform.
    if shutil.which("say"):
        voice = "Tingting" if culture_prefix == "zh" else "Samantha"
        say_path = path.with_name(path.stem + ".say.wav")
        try:
            proc = subprocess.run(
                [
                    "say",
                    "-v",
                    voice,
                    "--file-format=WAVE",
                    "--data-format=LEI16@16000",
                    "-o",
                    str(say_path),
                    text,
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
            if proc.returncode == 0 and say_path.exists() and say_path.stat().st_size > 8000:
                say_path.replace(path)
                return path
        except (OSError, subprocess.TimeoutExpired):
            pass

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

    # Snap near the middle speech burst (4.0s ~ 6.8s) bounded by silence gaps (3.0~4.0s, 6.8~7.8s)
    s_ms, e_ms = audio_dsp.snap_clip_bounds(
        3950,
        6850,
        ac["pause_gaps"],
        ac["duration_ms"],
        prev_end_ms=3000,
        next_start_ms=7800,
    )
    assert 3700 <= s_ms <= 4050
    assert 6750 <= e_ms <= 7200

    out_wav = tmp_path / "slice.wav"
    audio_dsp.slice_audio_clip(wav, s_ms, e_ms, out_wav)
    assert out_wav.exists() and out_wav.stat().st_size > 2000
    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        sliced_s = wf.getnframes() / wf.getframerate()
        assert abs(sliced_s - (e_ms - s_ms) / 1000.0) < 0.15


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
            # Cookie-auth adaptation: every business endpoint now needs a logged-in account.
            login_cookie(client)
            # 1. Health & Bootstrap
            h = client.get("/api/health")
            assert h.status_code == 200
            h_json = h.json()
            assert h_json["status"] == "ok"

            boot = client.get("/api/bootstrap")
            assert boot.status_code == 200
            b_json = boot.json()
            # Model availability moved out of /api/health into /api/bootstrap.
            assert b_json["models"]["omni"]["configured"] is True
            assert b_json["models"]["text"]["configured"] is True
            assert b_json["daily_combo"]["warmup"]["code"] in ("M01", "M24", "M02")
            assert len(b_json["studio"]["warmups"]) == 3
            assert len(b_json["studio"]["practices"]) == 5

            # Practice attempt: charge 5 energy + obtain the one-time attempt credential.
            start = client.post("/api/practice/start")
            assert start.status_code == 200, start.text
            attempt_id = start.json()["attempt_id"]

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
                        "attempt_id": attempt_id,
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
                        "attempt_id": attempt_id,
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
            login_cookie(client)
            start = client.post("/api/practice/start")
            assert start.status_code == 200, start.text
            attempt_id = start.json()["attempt_id"]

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
                        "attempt_id": attempt_id,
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
                        "attempt_id": attempt_id,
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
            # Live OMNI ASR occasionally drops one of the five injected fillers
            # between runs (observed 3 vs 4 on identical audio); >=3 still
            # proves filler preservation is enabled.
            assert ac["filler_words_count"] >= 3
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
            login_cookie(client)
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
        assert len(all_ach) == 28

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


def test_wav_pipeline_and_adaptive_alignment(tmp_path: Path):
    """Verify pure-Python WAV resampling (48kHz stereo -> 16kHz mono), pause-gap alignment, and adaptive slicing."""
    # 1. Generate 48kHz stereo WAV and normalize to 16kHz mono WAV without ffmpeg
    src_48k = tmp_path / "stereo_48k.wav"
    sr_in = 48000
    dur_s = 1.5
    n_in = int(sr_in * dur_s)
    frames = []
    for i in range(n_in):
        v = int(12000 * math.sin(2 * math.pi * 220.0 * (i / sr_in)))
        frames.append(v)
        frames.append(v)
    with wave.open(str(src_48k), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr_in)
        wf.writeframes(struct.pack(f"<{len(frames)}h", *frames))

    dst_16k = tmp_path / "mono_16k.wav"
    audio_dsp.convert_to_wav16k(src_48k, dst_16k)
    with wave.open(str(dst_16k), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        assert abs(wf.getnframes() / 16000.0 - dur_s) < 0.05

    # 2. Unequal speech + long thinking pause audio:
    # S1: 0.4s~2.6s (2.2s), pause 2.6s~5.4s (2.8s!), S2: 5.4s~10.6s (5.2s), pause 10.6s~12.2s, S3: 12.2s~14.6s (2.4s)
    wav = _make_synthetic_cadence_wav(
        tmp_path / "unequal_pauses.wav",
        [(0.4, 2.6), (5.4, 10.6), (12.2, 14.6)],
    )
    ac = audio_dsp.analyze_acoustics(wav)
    raw_segs = [
        {"text": "先说结论，核心进展顺利。"},
        {"text": "目前最大的卡点在于支付接口联调，这会直接影响我们本周五的灰度发布节奏，需要立刻协调。"},
        {"text": "因此请大家今天下午三点前对齐排期。"},
    ]
    aligned = evaluator.split_and_align_sentences("", raw_segs, ac)
    assert len(aligned) == 3
    # Pause-gap snapping must lock S1 end near 2.6s, S2 start near 5.4s, S2 end near 10.6s, S3 start near 12.2s!
    assert abs(aligned[0]["end_ms"] - 2600) <= 300
    assert abs(aligned[1]["start_ms"] - 5400) <= 300
    assert abs(aligned[1]["end_ms"] - 10600) <= 300
    assert abs(aligned[2]["start_ms"] - 12200) <= 300

    # 3. Adaptive slicing respects natural sentence duration (short ~2.5s stays short, long ~13s stays complete)
    short_s, short_e = audio_dsp.snap_clip_bounds(
        aligned[0]["start_ms"],
        aligned[0]["end_ms"],
        ac["pause_gaps"],
        ac["duration_ms"],
        prev_end_ms=None,
        next_start_ms=aligned[1]["start_ms"],
    )
    short_dur = short_e - short_s
    assert 2000 <= short_dur <= 3000  # NOT artificially padded to 4s or 10s!

    # Long 13.5s single sentence should NOT be chopped at 10s/11s
    long_s, long_e = audio_dsp.snap_clip_bounds(
        1000,
        14500,
        [[0, 900], [14600, 15500]],
        16000,
    )
    assert (long_e - long_s) >= 13200


def test_test_mode_catalog_and_custom_payloads(tmp_path: Path):
    """Verify /test redirect, complete unsampled catalog, and deterministic payload builder."""
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_tm_catalog.db"
    db.CLIPS_DIR = tmp_path / "clips_tm_catalog"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        with TestClient(app) as client:
            login_cookie(client)
            redir = client.get("/test?theme=dark", follow_redirects=False)
            assert redir.status_code == 307
            assert "test=1" in redir.headers["location"]
            assert "theme=dark" in redir.headers["location"]

            cat_resp = client.get("/api/test/catalog")
            assert cat_resp.status_code == 200, cat_resp.text
            cat = cat_resp.json()["catalog"]
            assert len(cat["warmups"]["M01"]["items"]) == 24
            assert len(cat["warmups"]["M24"]["items"]) == 4
            assert len(cat["warmups"]["M02"]["items"]) == 20
            zh_twisters = [t for t in cat["warmups"]["M02"]["items"] if t.get("lang") == "zh"]
            en_twisters = [t for t in cat["warmups"]["M02"]["items"] if t.get("lang") == "en"]
            assert len(zh_twisters) == 10
            assert len(en_twisters) == 10
            assert any("灰化肥会挥发" in t["text"] for t in zh_twisters)
            assert len(cat["practices"]["M06"]["items"]) == 6
            assert len(cat["practices"]["M07"]["items"]) == 6
            assert len(cat["practices"]["M09"]["items"]) == 4
            assert len(cat["practices"]["M10"]["items"]) == 4
            assert len(cat["practices"]["M19"]["items"]) == 4
            assert len(cat["daily_tips"]) == 6

            # Build M01 custom ordered subset + M10 custom inject word & fast trigger sec
            sb_headers = {"X-iTALK-User-Id": db.TEST_SANDBOX_USER_ID}
            build1 = client.post(
                "/api/test/build-combo",
                headers=sb_headers,
                json={
                    "warmup_code": "M01",
                    "warmup_card_ids": ["m01-7", "m01-2", "m01-12"],
                    "warmup_interval_ms": 1500,
                    "practice_code": "M10",
                    "practice_item_id": "m10-2",
                    "practice_overrides": {"inject_word": "指南针", "inject_at_sec": 6},
                    "tip_index": 2,
                    "persist_daily_combo": True,
                },
            )
            assert build1.status_code == 200, build1.text
            b1 = build1.json()
            assert b1["reroll_remaining"] == 1
            assert [c["id"] for c in b1["daily_combo"]["warmup"]["cards"]] == ["m01-7", "m01-2", "m01-12"]
            assert b1["daily_combo"]["warmup"]["interval_ms"] == 1500
            assert b1["daily_combo"]["practice"]["id"] == "m10-2"
            assert b1["daily_combo"]["practice"]["inject_word"] == "指南针"
            assert b1["daily_combo"]["practice"]["inject_at_sec"] == 6
            assert b1["daily_combo"]["tip"] == curriculum.DAILY_TIPS[2]

            # Build custom English M02 twister + M19 fast interrupt override
            build2 = client.post(
                "/api/test/build-combo",
                headers=sb_headers,
                json={
                    "warmup_code": "M02",
                    "warmup_custom_title": "English Twister",
                    "warmup_custom_text": "Peter Piper picked a peck of pickled peppers.",
                    "warmup_target_reps": 2,
                    "practice_code": "M19",
                    "practice_item_id": "m19-2",
                    "practice_overrides": {"interrupt_at_sec": 7, "interrupt_speaker": "严苛VP"},
                },
            )
            assert build2.status_code == 200
            b2 = build2.json()["daily_combo"]
            assert b2["warmup"]["id"] == "m02-custom"
            assert b2["warmup"]["target_reps"] == 2
            assert "Peter Piper" in b2["warmup"]["text"]
            assert b2["practice"]["interrupt_at_sec"] == 7
            assert b2["practice"]["interrupt_speaker"] == "严苛VP"
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_test_mode_sandbox_isolation_seeding_and_reset(tmp_path: Path, monkeypatch):
    """Verify sandbox isolation strictly protects local-mvp-user data and clips."""
    from app import ai_clients

    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_tm_sandbox.db"
    db.CLIPS_DIR = tmp_path / "clips_tm_sandbox"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        # Create one real session + clip for production local-mvp-user
        prod_clip = db.CLIPS_DIR / "prod_keep.wav"
        _make_synthetic_cadence_wav(prod_clip, [(0.2, 1.5)])
        db.save_practice_session(
            practice_type="M07",
            prompt_payload={"title": "Prod Session"},
            transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 1500, "text": "Prod"}],
            acoustic_summary={"duration_s": 1.5},
            ai_feedback={"scores": {"fluency": 85, "structure": 85, "presence": 85, "vocal_energy": 85}},
            highlight_clip_url="/api/clips/prod_keep.wav",
            improve_clip_url=None,
            user_id=db.DEFAULT_USER_ID,
        )

        # The weekly report calls the TEXT model when not cached; keep this
        # non-live regression hermetic by failing fast (the route falls back
        # to its deterministic advice/title paths).
        async def no_live_llm(**_kwargs):
            raise RuntimeError("live TEXT model disabled in isolated regression test")

        monkeypatch.setattr(ai_clients, "chat_text_json", no_live_llm)

        sb_headers = {"X-iTALK-User-Id": db.TEST_SANDBOX_USER_ID}
        with TestClient(app) as client:
            login_cookie(client)
            # 1. Seed rich weekly history into sandbox
            seed_resp = client.post("/api/test/seed", json={"preset": "weekly_rich"})
            assert seed_resp.status_code == 200, seed_resp.text
            assert seed_resp.json()["summary"]["total_sessions"] == 3

            # Sandbox weekly report has 3 sessions; production still has only 1!
            wk_sb = client.get("/api/weekly-report", headers=sb_headers).json()
            wk_prod = client.get("/api/weekly-report").json()
            assert wk_sb["session_count"] == 3
            assert wk_prod["session_count"] == 1

            # 2. Reroll in sandbox and reset reroll_only without wiping sandbox sessions
            r1 = client.post("/api/daily-combo/reroll", headers=sb_headers)
            assert r1.status_code == 200
            assert r1.json()["reroll_remaining"] == 0
            rr = client.post("/api/test/reset", json={"scope": "reroll_only", "target_user": "sandbox"})
            assert rr.status_code == 200
            assert rr.json()["summary"]["reroll_remaining"] == 1
            assert rr.json()["summary"]["total_sessions"] == 3

            # 3. Resetting production without confirmation must be rejected (400)
            bad_reset = client.post("/api/test/reset", json={"scope": "all", "target_user": "production"})
            assert bad_reset.status_code == 400

            # 4. Resetting sandbox wipes sandbox sessions & clips, while production session & clip remain untouched!
            sb_reset = client.post("/api/test/reset", json={"scope": "all", "target_user": "sandbox"})
            assert sb_reset.status_code == 200
            assert sb_reset.json()["summary"]["total_sessions"] == 0
            assert prod_clip.exists()
            assert len(db.list_recent_sessions(user_id=db.DEFAULT_USER_ID)) == 1
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_test_mode_synthesis_and_mock_preview(tmp_path: Path):
    """Verify WAV synthesis with explicit pause insertion and zero-API UI preview endpoints."""
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_tm_synth.db"
    db.CLIPS_DIR = tmp_path / "clips_tm_synth"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        sb_headers = {"X-iTALK-User-Id": db.TEST_SANDBOX_USER_ID}
        with TestClient(app) as client:
            login_cookie(client)
            # 1. Synthesize multi-sentence WAV with explicit 900ms inter-sentence pauses
            s_resp = client.post(
                "/api/test/synthesize-speech",
                json={
                    "text": "第一句话停顿测试。\n第二句话停顿测试。\n第三句话收尾。",
                    "lang": "zh",
                    "mode": "sapi",
                    "pause_ms": 900,
                },
            )
            assert s_resp.status_code == 200
            assert s_resp.headers["content-type"].startswith("audio/wav")
            wav_file = tmp_path / "synth_m24.wav"
            wav_file.write_bytes(s_resp.content)
            ac = audio_dsp.analyze_acoustics(wav_file)
            assert ac["duration_ms"] >= 2500
            assert len([s for s in ac["silence_segments"] if (s[1] - s[0]) >= 650]) >= 2

            # 2. Zero-API UI previews (warmup_reward, feedback_clean, feedback_redcard) + mock reflect
            for kind in ("warmup_reward", "feedback_clean", "feedback_redcard"):
                p_resp = client.post("/api/test/mock-preview", headers=sb_headers, json={"kind": kind})
                assert p_resp.status_code == 200, p_resp.text
                pj = p_resp.json()
                if kind == "warmup_reward":
                    assert pj["passed"] is True and pj["score"] >= 80
                else:
                    assert pj["session_id"].startswith("mock-preview-")
                    assert pj["ai_feedback"]["pre_apology_alert"]["triggered"] is (kind == "feedback_redcard")
                    ref = client.post(
                        f"/api/sessions/{pj['session_id']}/reflect",
                        headers=sb_headers,
                        json={"reflection_good": "测试", "reflection_next_focus": "测试"},
                    )
                    assert ref.status_code == 200
                    assert ref.json()["is_mock_preview"] is True
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_economy_energy_amethysts_shields_and_migration(tmp_path: Path):
    """Verify ability score, +5 amethyst level-up rewards, energy deduction/24:00 refill, shop limits, auto-shield & legacy migration."""
    import sqlite3
    from datetime import date, timedelta

    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_economy.db"
    db.CLIPS_DIR = tmp_path / "clips_economy"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Legacy schema migration safety check (pre-v3.2 table without economy columns)
        with sqlite3.connect(db.DB_PATH) as conn:
            conn.execute(
                """
                CREATE TABLE profiles (
                  id TEXT PRIMARY KEY,
                  nickname TEXT DEFAULT '即席练习者',
                  current_streak INT DEFAULT 0,
                  longest_streak INT DEFAULT 0,
                  streak_freeze_left INT DEFAULT 1,
                  xp_agility INT DEFAULT 0,
                  xp_structure INT DEFAULT 0,
                  xp_composure INT DEFAULT 0,
                  last_practice_date TEXT,
                  daily_quota_used INT DEFAULT 0,
                  quota_reset_date TEXT,
                  created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                "INSERT INTO profiles (id, xp_agility, xp_structure, xp_composure) VALUES (?, 30, 30, 30)",
                (db.DEFAULT_USER_ID,),
            )
            conn.commit()

        db.init_db()
        migrated = db.get_profile()
        assert migrated["amethysts"] == 5
        assert migrated["energy"] == 5
        assert migrated["streak_freeze_left"] == 1
        assert migrated["ability_score"] == 1.3
        assert migrated["ability_reward_level"] == 1
        assert migrated["practice_language"] == "zh"

        # Reset to clean fresh state for full economy flow testing
        db.reset_local_data()
        with TestClient(app) as client:
            login_cookie(client)
            # 2. Opening gifts & bootstrap payload
            boot = client.get("/api/bootstrap").json()
            p0 = boot["profile"]
            assert p0["amethysts"] == 5
            assert p0["energy"] == 5
            assert p0["energy_max"] == 5
            assert p0["streak_freeze_left"] == 1
            assert p0["streak_freeze_max"] == 2
            assert p0["ability_score"] == 1.0
            assert len(boot["shop_items"]) == 2

            # 3. Clicking Start deducts 5 energy immediately; insufficient energy blocks start with 409
            s1 = client.post("/api/practice/start")
            assert s1.status_code == 200, s1.text
            assert s1.json()["energy_spent"] == 5
            assert s1.json()["profile"]["energy"] == 0

            s2 = client.post("/api/practice/start")
            assert s2.status_code == 409

            # 4. Buying energy 1:1 with amethysts (partial + full) & rejecting overflow / insufficient amethysts
            buy_e2 = client.post("/api/shop/purchase", json={"item_key": "energy", "quantity": 2})
            assert buy_e2.status_code == 200, buy_e2.text
            assert buy_e2.json()["cost"] == 2
            assert buy_e2.json()["profile"]["energy"] == 2
            assert buy_e2.json()["profile"]["amethysts"] == 3

            # Overflow above 5 rejected
            buy_over = client.post("/api/shop/purchase", json={"item_key": "energy", "quantity": 4})
            assert buy_over.status_code == 400

            # Buy remaining 3 energy with remaining 3 amethysts -> 5/5 energy, 0 amethysts
            buy_e3 = client.post("/api/shop/purchase", json={"item_key": "energy", "quantity": 3})
            assert buy_e3.status_code == 200
            assert buy_e3.json()["profile"]["energy"] == 5
            assert buy_e3.json()["profile"]["amethysts"] == 0

            # Insufficient amethysts for shield rejected
            buy_shield_poor = client.post("/api/shop/purchase", json={"item_key": "streak_shield", "quantity": 1})
            assert buy_shield_poor.status_code == 400

            # 5. Ability integer level-up grants +5 amethysts (1.x -> 2.0) and never double-awards
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE profiles SET xp_agility = 96, xp_structure = 96, xp_composure = 96 WHERE id = ?",
                    (db.DEFAULT_USER_ID,),
                )
                conn.commit()
            assert db.get_profile()["ability_score"] == 2.0 or db.get_profile()["ability_score"] == 1.9
            # Set to 90, 90, 90 -> 1.9, then award warmup XP -> crosses 2.0 -> +5 amethysts!
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE profiles SET xp_agility = 90, xp_structure = 90, xp_composure = 90, ability_reward_level = 1, amethysts = 0 WHERE id = ?",
                    (db.DEFAULT_USER_ID,),
                )
                conn.commit()
            assert db.get_profile()["ability_score"] == 1.9
            w_res = db.award_warmup_xp("M01", 96)  # +8 agility -> sum=278 -> avg=1.926 -> 1.9 (not yet 2.0)
            assert w_res["amethyst_reward"]["amethyst_gained"] == 0
            assert w_res["profile"]["amethysts"] == 0

            # Push past 2.0 via practice session (+~60 total XP -> ~2.1)
            saved = db.save_practice_session(
                practice_type="M07",
                prompt_payload={"title": "Level up test"},
                transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 3000, "text": "Hello"}],
                acoustic_summary={"duration_s": 3.0},
                ai_feedback={"scores": {"fluency": 85, "structure": 85, "presence": 85, "vocal_energy": 85}},
                highlight_clip_url=None,
                improve_clip_url=None,
            )
            assert saved["amethyst_reward"]["ability_level_up"] is True
            assert saved["amethyst_reward"]["amethyst_gained"] == 5
            assert saved["amethyst_reward"]["new_int"] == 2
            assert saved["profile"]["amethysts"] == 5
            assert saved["profile"]["ability_score"] >= 2.0

            # Another warmup still in 2.x must NOT double-award
            w_res2 = db.award_warmup_xp("M24", 90)
            assert w_res2["amethyst_reward"]["amethyst_gained"] == 0
            assert w_res2["profile"]["amethysts"] == 5

            # 6. Purchase Streak Shield for 5 amethysts (1 -> 2), then max cap (2/2) blocks buying more
            buy_sh = client.post("/api/shop/purchase", json={"item_key": "streak_shield", "quantity": 1})
            assert buy_sh.status_code == 200, buy_sh.text
            assert buy_sh.json()["profile"]["streak_freeze_left"] == 2
            assert buy_sh.json()["profile"]["amethysts"] == 0

            # Give 10 amethysts and confirm max cap of 2 shields is strictly enforced
            with db.get_conn() as conn:
                conn.execute("UPDATE profiles SET amethysts = 10 WHERE id = ?", (db.DEFAULT_USER_ID,))
                conn.commit()
            buy_sh_cap = client.post("/api/shop/purchase", json={"item_key": "streak_shield", "quantity": 1})
            assert buy_sh_cap.status_code == 400

            # 7. Daily 24:00 energy auto-refill check
            s_drain = client.post("/api/practice/start")
            assert s_drain.status_code == 200
            assert db.get_profile()["energy"] == 0
            tomorrow = date.today() + timedelta(days=1)
            p_tomorrow = db.get_profile(today=tomorrow)
            assert p_tomorrow["energy"] == 5
            assert p_tomorrow["energy_reset_date"] == tomorrow.isoformat()

            # 8. Automatic Streak Shield protection (2 shields cover 2 consecutive missed days!)
            base_day = date.today() - timedelta(days=3)
            with db.get_conn() as conn:
                conn.execute(
                    """
                    UPDATE profiles
                    SET current_streak = 5, longest_streak = 5,
                        streak_freeze_left = 2, streak_protected_date = NULL,
                        last_practice_date = ?
                    WHERE id = ?
                    """,
                    (base_day.isoformat(), db.DEFAULT_USER_ID),
                )
                conn.commit()
            # Missed 2 full days -> 2 shields automatically consumed, streak stays 5!
            p_saved = db.get_profile()
            assert p_saved["current_streak"] == 5
            assert p_saved["streak_freeze_left"] == 0
            # Re-fetching same day is idempotent
            p_saved2 = db.get_profile()
            assert p_saved2["current_streak"] == 5
            assert p_saved2["streak_freeze_left"] == 0

            # Missing 2 days with only 1 shield breaks the streak
            with db.get_conn() as conn:
                conn.execute(
                    """
                    UPDATE profiles
                    SET current_streak = 5, streak_freeze_left = 1,
                        streak_protected_date = NULL, last_practice_date = ?
                    WHERE id = ?
                    """,
                    (base_day.isoformat(), db.DEFAULT_USER_ID),
                )
                conn.commit()
            p_broken = db.get_profile()
            assert p_broken["current_streak"] == 0
            assert p_broken["streak_freeze_left"] == 0

            # 9. Test Mode sandbox profile-tune API (energy, atomic amethysts_delta, shield, xp_delta integer reward)
            db.reset_local_data(user_id=db.TEST_SANDBOX_USER_ID)
            t1 = client.post("/api/test/profile-tune", json={"energy": 0})
            assert t1.status_code == 200 and t1.json()["profile"]["energy"] == 0
            t2 = client.post("/api/test/profile-tune", json={"energy": 5})
            assert t2.status_code == 200 and t2.json()["profile"]["energy"] == 5
            t3 = client.post("/api/test/profile-tune", json={"amethysts_delta": 5})
            assert t3.status_code == 200 and t3.json()["profile"]["amethysts"] == 10
            t4 = client.post("/api/test/profile-tune", json={"streak_freeze_left": 0})
            assert t4.status_code == 200 and t4.json()["profile"]["streak_freeze_left"] == 0
            # Two +50 XP pushes (1.0 -> 1.5 -> 2.0) must trigger +5 amethyst integer reward!
            t5 = client.post("/api/test/profile-tune", json={"xp_delta": 50})
            assert t5.status_code == 200
            assert t5.json()["profile"]["ability_score"] == 1.5
            assert t5.json()["amethyst_reward"]["amethyst_gained"] == 0
            t6 = client.post("/api/test/profile-tune", json={"xp_delta": 50})
            assert t6.status_code == 200
            assert t6.json()["profile"]["ability_score"] == 2.0
            assert t6.json()["amethyst_reward"]["amethyst_gained"] == 5
            assert t6.json()["profile"]["amethysts"] == 15
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_settings_language_and_28_achievement_tree(tmp_path: Path):
    """Verify practice_language settings API, bilingual combo routing, and 5-branch 28-achievement tree."""
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_settings_ach.db"
    db.CLIPS_DIR = tmp_path / "clips_settings_ach"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        with TestClient(app) as client:
            login_cookie(client)
            # 1. Settings API: default zh -> switch en -> random -> invalid rejected
            boot = client.get("/api/bootstrap").json()
            assert boot["profile"]["practice_language"] == "zh"
            assert boot["daily_combo"]["lang"] == "zh"
            assert len(boot["achievements"]) == 28
            assert len(boot["achievement_branches"]) == 5

            s_en = client.post("/api/profile/settings", json={"practice_language": "en"})
            assert s_en.status_code == 200, s_en.text
            assert s_en.json()["profile"]["practice_language"] == "en"
            assert s_en.json()["daily_combo"]["lang"] == "en"
            assert s_en.json()["daily_combo"]["warmup"]["lang"] == "en"
            assert s_en.json()["daily_combo"]["practice"]["lang"] == "en"
            assert s_en.json()["reroll_remaining"] == 1

            s_rand = client.post("/api/profile/settings", json={"practice_language": "random"})
            assert s_rand.status_code == 200
            assert s_rand.json()["profile"]["practice_language"] == "random"
            assert s_rand.json()["daily_combo"]["lang"] in ("zh", "en")

            s_bad = client.post("/api/profile/settings", json={"practice_language": "fr"})
            assert s_bad.status_code == 400

            # Switching language after a reroll updates combo without resetting reroll count
            rr = client.post("/api/daily-combo/reroll")
            assert rr.status_code == 200 and rr.json()["reroll_remaining"] == 0
            s_zh = client.post("/api/profile/settings", json={"practice_language": "zh"})
            assert s_zh.status_code == 200
            assert s_zh.json()["daily_combo"]["lang"] == "zh"
            assert s_zh.json()["reroll_remaining"] == 0

            # 2. 25-Achievement Tree holistic evaluation across all 5 branches
            combos = [
                ("M01", "M06", "zh", {"fluency": 92, "structure": 91, "presence": 93, "vocal_energy": 92}, 0),
                ("M24", "M07", "en", {"fluency": 88, "structure": 86, "presence": 90, "vocal_energy": 88}, 0),
                ("M02", "M09", "zh", {"fluency": 85, "structure": 84, "presence": 88, "vocal_energy": 86}, 1),
                ("M01", "M10", "zh", {"fluency": 86, "structure": 85, "presence": 87, "vocal_energy": 85}, 0),
                ("M02", "M19", "en", {"fluency": 89, "structure": 88, "presence": 91, "vocal_energy": 90}, 0),
            ]
            last_sid = ""
            for idx, (w_code, p_code, lang, sc, fillers) in enumerate(combos):
                saved = db.save_practice_session(
                    practice_type=p_code,
                    prompt_payload={"title": f"Session {idx + 1}", "lang": lang},
                    transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 6000, "text": "Hello world"}],
                    acoustic_summary={
                        "language": lang,
                        "duration_s": 12.0,
                        "effective_speech_s": 9.5,
                        "word_count": 32,
                        "valid_pause_count": 3,
                        "valid_pause_ratio": 0.12,
                        "pitch_variation_level": "balanced",
                        "filler_words_count": fillers,
                    },
                    ai_feedback={
                        "scores": sc,
                        "pre_apology_alert": {"triggered": False},
                        "structure_check": {"bluf_first_10s": True},
                        "special_mode_check": {"passed": True},
                    },
                    highlight_clip_url=None,
                    improve_clip_url=None,
                    warmup_type=w_code,
                )
                last_sid = saved["session_id"]
                db.save_reflection(last_sid, "切题清晰", "继续保持停顿")

            newly, all_ach = db.evaluate_and_unlock_achievements(last_sid)
            assert len(all_ach) == 28
            by_key = {a["key"]: a for a in all_ach}
            expected_unlocked = {
                "first_loop",
                "zero_apology",
                "zero_apology_5",
                "zero_filler",
                "breath_master",
                "vocal_charm",
                "bluf_ace",
                "high_score_85",
                "high_score_90",
                "perfect_quad",
                "warmup_all",
                "practice_all",
                "twist_ace",
                "reclaim_ace",
                "bilingual_speaker",
                "sessions_5",
            }
            for k in expected_unlocked:
                assert by_key[k]["unlocked"] is True, f"Expected {k} to be unlocked"
                assert by_key[k]["progress_pct"] == 100

            # Still-locked achievements report real partial progress
            assert by_key["reflect_10"]["unlocked"] is False
            assert by_key["reflect_10"]["progress_current"] == 5
            assert by_key["reflect_10"]["progress_pct"] == 50
            assert by_key["sessions_20"]["progress_current"] == 5
            assert by_key["sessions_20"]["progress_pct"] == 25

            # Re-evaluating is strictly idempotent
            newly_again, _ = db.evaluate_and_unlock_achievements(last_sid)
            assert newly_again == []
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_twister_speed_achievements_and_icon_assets(tmp_path: Path):
    """Verify 绕口令能手/高手/大师 (10s/7s/5s, 3 reps, >=99%) and all 28 Duolingo badge icon assets."""
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_twister_ach.db"
    db.CLIPS_DIR = tmp_path / "clips_twister_ach"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        # 1. All 28 achievements have valid static minimalist SVG icon assets served via HTTP 200
        #    and strictly obey T1->sage(绿), T2->slate(蓝), T3->ochre(金), T4->amethyst(紫)
        expected_tier_tone = {1: "sage", 2: "slate", 3: "ochre", 4: "amethyst"}
        assets_dir = Path(__file__).resolve().parent.parent / "app" / "static" / "assets" / "achievements"
        with TestClient(app) as client:
            login_cookie(client)
            boot = client.get("/api/bootstrap").json()
            assert len(boot["achievements"]) == 28
            for ach in boot["achievements"]:
                icon_file = assets_dir / f"{ach['key']}.svg"
                assert icon_file.is_file() and icon_file.stat().st_size > 1_000, f"Missing SVG icon for {ach['key']}"
                assert "<svg" in icon_file.read_text(encoding="utf-8")[:120]
                assert ach["icon_url"] == f"/static/assets/achievements/{ach['key']}.svg"
                assert ach["tone"] == expected_tier_tone[ach["tier"]], f"Tier/tone mismatch for {ach['key']}"
            # Spot-check static serving across all 4 tiers + tongue-twister series
            for key in ("first_loop", "twister_adept", "twister_pro", "twister_master", "ability_lv5"):
                resp = client.get(f"/static/assets/achievements/{key}.svg")
                assert resp.status_code == 200
                assert "image/svg+xml" in resp.headers["content-type"]

        # 2. Sub-threshold M02 sessions (2 reps or <99% accuracy) must NOT unlock twister badges
        db.save_practice_session(
            practice_type="M07",
            prompt_payload={"title": "Twister 2 reps only"},
            transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 3000, "text": "test"}],
            acoustic_summary={"duration_s": 3.0},
            ai_feedback={"scores": {"fluency": 80, "structure": 80, "presence": 80, "vocal_energy": 80}},
            highlight_clip_url=None,
            improve_clip_url=None,
            warmup_type="M02",
            warmup_metrics={"duration_s": 4.2, "speech_span_s": 3.9, "accuracy_pct": 100, "estimated_reps": 2},
        )
        db.save_practice_session(
            practice_type="M07",
            prompt_payload={"title": "Twister 98% accuracy"},
            transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 3000, "text": "test"}],
            acoustic_summary={"duration_s": 3.0},
            ai_feedback={"scores": {"fluency": 80, "structure": 80, "presence": 80, "vocal_energy": 80}},
            highlight_clip_url=None,
            improve_clip_url=None,
            warmup_type="M02",
            warmup_metrics={"duration_s": 4.5, "speech_span_s": 4.1, "accuracy_pct": 98, "estimated_reps": 3},
        )
        _, all_ach = db.evaluate_and_unlock_achievements()
        by_key = {a["key"]: a for a in all_ach}
        for k in ("twister_adept", "twister_pro", "twister_master"):
            assert by_key[k]["unlocked"] is False
            assert by_key[k]["progress_pct"] == 0
            assert by_key[k]["progress_current"] is None

        # 3. 12.0s (3 reps, 99%) records best time & reports monotonic partial progress without unlocking
        db.record_twister_3rep_best(12.0)
        _, all_ach = db.evaluate_and_unlock_achievements()
        by_key = {a["key"]: a for a in all_ach}
        assert by_key["twister_adept"]["unlocked"] is False
        assert by_key["twister_adept"]["progress_current"] == 12.0
        assert by_key["twister_adept"]["progress_pct"] == 83
        assert by_key["twister_pro"]["progress_pct"] == 58
        assert by_key["twister_master"]["progress_pct"] == 42

        # 4. 8.5s -> unlocks 绕口令能手 (<=10s), leaves 高手 (<=7s) & 大师 (<=5s) locked
        db.record_twister_3rep_best(8.5)
        newly_1, all_ach = db.evaluate_and_unlock_achievements()
        assert {a["key"] for a in newly_1} == {"twister_adept"}
        by_key = {a["key"]: a for a in all_ach}
        assert by_key["twister_adept"]["unlocked"] is True
        assert by_key["twister_pro"]["unlocked"] is False
        assert by_key["twister_pro"]["progress_pct"] == 82
        assert by_key["twister_master"]["unlocked"] is False

        # 5. 6.4s -> unlocks 绕口令高手 (<=7s)
        db.record_twister_3rep_best(6.4)
        newly_2, all_ach = db.evaluate_and_unlock_achievements()
        assert {a["key"] for a in newly_2} == {"twister_pro"}
        by_key = {a["key"]: a for a in all_ach}
        assert by_key["twister_pro"]["unlocked"] is True
        assert by_key["twister_master"]["unlocked"] is False
        assert by_key["twister_master"]["progress_pct"] == 78

        # 6. 4.6s -> unlocks 绕口令大师 (<=5s) and stays idempotent
        db.record_twister_3rep_best(4.6)
        newly_3, all_ach = db.evaluate_and_unlock_achievements()
        assert {a["key"] for a in newly_3} == {"twister_master"}
        by_key = {a["key"]: a for a in all_ach}
        assert by_key["twister_master"]["unlocked"] is True
        assert by_key["twister_master"]["progress_current"] == 4.6
        assert by_key["twister_master"]["progress_pct"] == 100
        newly_dup, _ = db.evaluate_and_unlock_achievements()
        assert newly_dup == []

        # 7. Non-gating single-shot unlock via practice_sessions.warmup_metrics (fresh sandbox user hitting 4.9s)
        db.reset_local_data(user_id=db.TEST_SANDBOX_USER_ID)
        db.save_practice_session(
            practice_type="M06",
            prompt_payload={"title": "Supersonic Twister Session"},
            transcript_segments=[{"id": 1, "start_ms": 0, "end_ms": 4000, "text": "test"}],
            acoustic_summary={"duration_s": 4.0},
            ai_feedback={"scores": {"fluency": 82, "structure": 82, "presence": 82, "vocal_energy": 82}},
            highlight_clip_url=None,
            improve_clip_url=None,
            warmup_type="M02",
            warmup_metrics={"duration_s": 5.4, "speech_span_s": 4.9, "accuracy_pct": 99, "estimated_reps": 3},
            user_id=db.TEST_SANDBOX_USER_ID,
        )
        newly_sb, _ = db.evaluate_and_unlock_achievements(user_id=db.TEST_SANDBOX_USER_ID)
        sb_keys = {a["key"] for a in newly_sb}
        assert {"twister_adept", "twister_pro", "twister_master"}.issubset(sb_keys)
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_asr_completeness_chunked_retry_and_slice_guard(tmp_path: Path, monkeypatch):
    """Verify Layers 1-4 ASR reliability fallback:

    1. Pause-aligned WAV chunking (`split_wav_on_pauses`)
    2. Multi-signal completeness gate (`check_asr_completeness`) catches 8d3607ae-like 36 CPM,
       `finish_reason == "length"`, empty transcript, single-sentence long audio, and low English WPM
    3. Chunked concurrent retry rescues sparse single-sentence OMNI output into full aligned segments
    4. Double-failure sets `asr_quality_warning` and Layer 4 slice guard prevents duplicate full-length clips
    """
    import asyncio
    from app import ai_clients

    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_asr_guard.db"
    db.CLIPS_DIR = tmp_path / "clips_asr_guard"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        # 1. Build synthetic 76s speech WAV with clear pause gaps every ~6s
        segs = [(i * 6.0 + 0.4, i * 6.0 + 4.8) for i in range(12)]  # ~52.8s effective speech in ~71.4s
        long_wav = _make_synthetic_cadence_wav(tmp_path / "long_72s.wav", segs)
        ac = audio_dsp.analyze_acoustics(long_wav)
        chunks = audio_dsp.split_wav_on_pauses(
            long_wav,
            tmp_path / "chunks",
            target_chunk_s=24.0,
            min_chunk_s=12.0,
            max_chunk_s=32.0,
            acoustics=ac,
        )
        assert 2 <= len(chunks) <= 4
        assert chunks[0]["start_ms"] == 0
        assert chunks[-1]["end_ms"] == ac["duration_ms"]
        for c in chunks:
            assert c["path"].exists()
            assert (c["end_ms"] - c["start_ms"]) >= 10_000

        # 2. Completeness gate unit checks
        # Exact reproduction of sandbox session 8d3607ae (52.3s effective speech, 32 chars, 1 sentence)
        bad_ac = {"effective_speech_ms": 52300}
        one_sent = [{"id": 1, "text": "在看了这本书之前，我对佛教的历史，及佛教的一些核心思想总是模模糊糊的。"}]
        q_bad = evaluator.check_asr_completeness(one_sent[0]["text"], one_sent, bad_ac, {"finish_reason": "stop"})
        assert q_bad["needs_retry"] is True
        assert "low_char_coverage" in q_bad["reasons"]
        assert "single_sentence_long_audio" in q_bad["reasons"]

        # Normal Chinese transcript passes cleanly
        good_zh = "我想给大家分享一本非常有意思的书叫《佛门史话》。" * 8
        good_sents = [{"id": i + 1, "text": "我想给大家分享一本非常有意思的书叫《佛门史话》。"} for i in range(8)]
        q_ok = evaluator.check_asr_completeness(good_zh, good_sents, {"effective_speech_ms": 45000}, {"finish_reason": "stop"})
        assert q_ok["needs_retry"] is False

        # Truncated finish_reason == "length" always triggers retry
        q_trunc = evaluator.check_asr_completeness(good_zh, good_sents, {"effective_speech_ms": 45000}, {"finish_reason": "length"})
        assert q_trunc["needs_retry"] is True
        assert "output_truncated" in q_trunc["reasons"]

        # Empty transcript with >=3s speech always triggers retry
        q_empty = evaluator.check_asr_completeness("", [], {"effective_speech_ms": 6000}, {"finish_reason": "stop"})
        assert q_empty["needs_retry"] is True
        assert "empty_transcript" in q_empty["reasons"]

        # Low English WPM triggers retry
        q_en_bad = evaluator.check_asr_completeness(
            "So basically I want to share a book today.",
            [{"id": 1, "text": "So basically I want to share a book today."}],
            {"effective_speech_ms": 30000},
            {"finish_reason": "stop"},
        )
        assert q_en_bad["needs_retry"] is True
        assert "low_word_coverage" in q_en_bad["reasons"]

        # 3. End-to-end mocked evaluate_practice: sparse initial OMNI -> chunked retry succeeds!
        async def fake_initial_sparse(*_args, **_kwargs):
            return {
                "engine": "qwen3.8-omni-flash (OMNI Audio)",
                "timestamp_source": "none",
                "transcript": "在看了这本书之前，我对佛教的历史总是模模糊糊的。",
                "raw_segments": [{"text": "在看了这本书之前，我对佛教的历史总是模模糊糊的。"}],
                "vocal_diag": {"tone_energy_score": 76, "sincerity_note": "声音沉稳"},
                "asr_meta": {"used_dedicated_asr": False, "finish_reason": "stop", "usage": {}},
            }

        retry_calls = []

        async def fake_chunked_success(chunk_list, **_kwargs):
            retry_calls.append(len(chunk_list))
            texts = [
                ("我想给大家分享一本非常有意思的历史书《佛门史话》。", ["我想给大家分享一本非常有意思的历史书《佛门史话》。", "在看了这本书之前，我对佛教的历史和核心思想总是模模糊糊的。"]),
                ("我知道释迦牟尼和禅宗等不同宗派，但他们的演变关系非常模糊。", ["我知道释迦牟尼和禅宗等不同宗派，但演变关系很模糊。", "这本书用清晰脉络把大乘小乘以及各宗派兴亡讲得非常透彻。"]),
                ("如果大家对佛教历史感兴趣，我建议明天就翻开第一章读十分钟。", ["如果大家对佛教历史或思想感兴趣，建议去读一读这本书。", "它语言幽默又好懂，非常适合入门。"]),
            ]
            out = []
            for idx, ch in enumerate(chunk_list):
                t_full, t_segs = texts[idx % len(texts)]
                out.append({
                    "start_ms": ch["start_ms"],
                    "end_ms": ch["end_ms"],
                    "path": ch["path"],
                    "transcript": t_full * 2,
                    "segments": [{"text": s} for s in (t_segs * 2)],
                    "finish_reason": "stop",
                    "usage": {},
                })
            return out

        async def fake_text_eval(*, system_prompt, user_payload, max_tokens=2200):
            del system_prompt, max_tokens
            sents = user_payload["sentences"]
            return {
                "scores": {"fluency": 84, "structure": 86, "presence": 85, "vocal_energy": 82},
                "overall_summary": "三段结构完整清晰。",
                "pre_apology_alert": {"triggered": False, "sentence_id": None, "phrase": "", "feedback": ""},
                "structure_check": {"bluf_first_10s": True, "covered_parts": ["Past", "Present", "Future"], "missing_parts": [], "comment": "完整"},
                "special_mode_check": {"passed": True, "note": "通过"},
                "clips": {
                    "highlight": {"sentence_ids": [sents[-1]["id"]], "reason": "收尾干脆"},
                    "improve": {"sentence_ids": [sents[0]["id"]], "reason": "可更简洁", "issue": "铺垫略长", "rewrite_demo": "先说结论。"},
                },
            }

        monkeypatch.setattr(ai_clients, "transcribe_and_listen", fake_initial_sparse)
        monkeypatch.setattr(ai_clients, "transcribe_wav_chunked_omni", fake_chunked_success)
        monkeypatch.setattr(ai_clients, "chat_text_json", fake_text_eval)

        res_ok = asyncio.run(
            evaluator.evaluate_practice(
                wav_path=long_wav,
                practice_type="M07",
                payload={"code": "M07", "name": "结构框架", "title": "测试书评"},
                events={},
                user_id=db.TEST_SANDBOX_USER_ID,
            )
        )
        assert len(retry_calls) == 1 and retry_calls[0] >= 2
        assert res_ok["rule_diagnostics"]["asr_meta"]["retried"] is True
        assert res_ok["rule_diagnostics"]["asr_meta"]["retry_accepted"] is True
        assert res_ok["acoustic_summary"]["asr_quality_warning"] is False
        assert len(res_ok["sentences"]) >= 6
        hi_clip = res_ok["ai_feedback"]["clips"]["highlight"]
        imp_clip = res_ok["ai_feedback"]["clips"]["improve"]
        assert hi_clip["duration_s"] < 25.0
        assert imp_clip["duration_s"] < 25.0
        assert hi_clip["start_ms"] != imp_clip["start_ms"]

        # 4. Double-failure test: retry also stays sparse -> warning=True & Layer 4 prevents identical 72s clips!
        async def fake_chunked_still_bad(chunk_list, **_kwargs):
            return [{
                "start_ms": ch["start_ms"],
                "end_ms": ch["end_ms"],
                "path": ch["path"],
                "transcript": "模模糊糊。" if idx == 0 else "",
                "segments": [{"text": "模模糊糊。"}] if idx == 0 else [],
                "finish_reason": "stop",
                "usage": {},
            } for idx, ch in enumerate(chunk_list)]

        monkeypatch.setattr(ai_clients, "transcribe_wav_chunked_omni", fake_chunked_still_bad)
        res_warn = asyncio.run(
            evaluator.evaluate_practice(
                wav_path=long_wav,
                practice_type="M07",
                payload={"code": "M07", "name": "结构框架", "title": "双失败测试"},
                events={},
                user_id=db.TEST_SANDBOX_USER_ID,
            )
        )
        assert res_warn["rule_diagnostics"]["asr_meta"]["retried"] is True
        assert res_warn["rule_diagnostics"]["asr_meta"]["retry_accepted"] is False
        assert res_warn["acoustic_summary"]["asr_quality_warning"] is True
        hi_w = res_warn["ai_feedback"]["clips"]["highlight"]
        imp_w = res_warn["ai_feedback"]["clips"]["improve"]
        assert hi_w["duration_s"] <= 20.0
        assert imp_w["duration_s"] <= 20.0
        assert imp_w["start_ms"] != hi_w["start_ms"]
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips


def test_history_summary_title_and_backfill(tmp_path: Path, monkeypatch):
    """Verify summary_title normalization (<=10 chars, strips mode prefixes) and lazy weekly backfill."""
    import asyncio
    from app import ai_clients

    # 1. Normalization & fallback rules
    assert evaluator._normalize_summary_title("结构框架 · 「AI人机协作做PPT。」") == "AI人机协作做PPT"
    assert evaluator._normalize_summary_title("这是一个非常非常长超过十个字的核心总结标题") == "这是一个非常非常长超"
    assert len(evaluator._normalize_summary_title("盲盒词：一把旧雨伞陪我走过雨夜街头")) <= 10
    assert evaluator._normalize_summary_title("Project Status Update for VP") == "Project Status"
    assert (
        evaluator._fallback_summary_title(
            "不好意思我有点紧张，在看了这本书之前，我对佛教的历史很模糊。"
        )
        == "在看了这本书之前"
    )

    # 2. Weekly report lazy backfill caches summary_title into SQLite
    orig_db, orig_clips = db.DB_PATH, db.CLIPS_DIR
    db.DB_PATH = tmp_path / "test_summary_title.db"
    db.CLIPS_DIR = tmp_path / "clips_summary_title"
    db.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()

    try:
        saved = db.save_practice_session(
            practice_type="M07",
            prompt_payload={"title": "跨部门分享 · 推荐一款让你效率翻倍的工具或书"},
            transcript_segments=[
                {"id": 1, "start_ms": 0, "end_ms": 4000, "text": "过去做PPT总是一个比较大的心理障碍，现在有了AI人机协作效率翻倍。"}
            ],
            acoustic_summary={"duration_s": 4.0},
            ai_feedback={"scores": {"fluency": 88, "structure": 91, "presence": 85, "vocal_energy": 93}},
            highlight_clip_url=None,
            improve_clip_url=None,
        )
        sid = saved["session_id"]

        calls: list[dict] = []

        async def fake_chat_text_json(*, system_prompt, user_payload, max_tokens=2200):
            calls.append(user_payload)
            if isinstance(user_payload, dict) and "items" in user_payload:
                return {"summaries": {sid: "结构框架 · AI人机协作做PPT！"}}
            return {"ai_weekly_advice": "保持结论先行，继续巩固高分维度。"}

        monkeypatch.setattr(ai_clients, "chat_text_json", fake_chat_text_json)

        wk1 = asyncio.run(evaluator.build_weekly_report(force_refresh=True))
        assert wk1["recent_sessions"][0]["ai_feedback"]["summary_title"] == "AI人机协作做PPT"

        # Persisted in DB so second call does not re-trigger summary LLM
        calls.clear()
        wk2 = asyncio.run(evaluator.build_weekly_report(force_refresh=False))
        assert wk2["recent_sessions"][0]["ai_feedback"]["summary_title"] == "AI人机协作做PPT"
        assert not any(isinstance(c, dict) and "items" in c for c in calls)
    finally:
        db.DB_PATH = orig_db
        db.CLIPS_DIR = orig_clips
