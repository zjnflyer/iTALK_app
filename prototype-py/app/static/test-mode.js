/* ==========================================================================
   iTALK Test Mode Workbench (External Side Panel)
   - Mounts strictly outside #app-shell so user-version UI & interactions stay
     100% identical to production.
   - Supports full mode & random-pool selection, sandbox isolation, one-click
     presets, audio upload / TTS end-to-end injection, zero-API UI preview,
     and real-time DSP / alignment diagnostics.
   ========================================================================== */

(function () {
  const $wb = document.getElementById("test-workbench");
  const $fab = document.getElementById("test-drawer-fab");
  if (!$wb || !window.__iTALK_APP__) return;

  const app = window.__iTALK_APP__;

  const tm = {
    enabled: false,
    collapsed: false,
    tab: "modes", // modes | audio | inspect | sandbox
    catalogData: null,
    targetUser: "sandbox", // sandbox | production
    phoneWidth: 420,
    themeChoice: "auto",

    // Selected Warm-up
    warmupCode: "M01",
    m01SelectedIds: [],
    m01IntervalMs: 2500,
    m24ItemId: "m24-1",
    m02ItemId: "m02-1",
    m02UseCustom: false,
    m02CustomTitle: "英文绕口令测试",
    m02CustomText: "Peter Piper picked a peck of pickled peppers.",
    m02TargetReps: 3,

    // Selected Practice
    practiceCode: "M07",
    practiceItemIds: {
      M06: "m06-1",
      M07: "m07-wsn",
      M09: "m09-1",
      M10: "m10-1",
      M19: "m19-1",
    },
    m06CustomKeyword: "",
    m10InjectWord: "",
    m10InjectAtSec: "",
    m19InterruptAtSec: "",
    m19Speaker: "",
    m19Text: "",

    // Daily tip selection (null = today's default)
    tipIndex: null,

    // Audio / TTS
    ttsText:
      "不好意思我有点紧张，那个其实我们这个新项目吧，目前整体进度已经完成了百分之八十。然后核心卡点在支付接口联调，可能会影响周五的灰度发布。因此我建议今天下午三点前后端先对齐排期，确保本周五顺利上线。",
    ttsLang: "zh",
    ttsMode: "sapi",
    ttsPauseMs: 0,
    ttsPreviewUrl: null,
    ttsLastEngine: "",
    ttsBusy: false,
    uploadFile: null,
    uploadBusy: false,
    micPerm: "unknown",

    // Diagnostics
    lastAnalysis: null,
    confirmProdReset: false,
    busyMsg: "",
  };

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function hasTestQueryFlag() {
    try {
      const p = new URLSearchParams(window.location.search);
      const val = (p.get("test") || p.get("mode") || "").toLowerCase();
      return val === "1" || val === "true" || val === "test";
    } catch {
      return false;
    }
  }

  function syncUrlTestParam(on) {
    try {
      const url = new URL(window.location.href);
      if (on) {
        url.searchParams.set("test", "1");
      } else {
        url.searchParams.delete("test");
        if (url.searchParams.get("mode") === "test") url.searchParams.delete("mode");
      }
      window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    } catch {}
  }

  function applyPhoneWidth(px) {
    tm.phoneWidth = px;
    document.documentElement.style.setProperty("--test-phone-width", `${px}px`);
  }

  function applyThemeChoice(choice) {
    tm.themeChoice = choice;
    try {
      const url = new URL(window.location.href);
      if (choice === "auto") {
        localStorage.removeItem("morning_mist_theme");
        url.searchParams.delete("theme");
      } else {
        localStorage.setItem("morning_mist_theme", choice);
        url.searchParams.set("theme", choice);
      }
      window.history.replaceState({}, "", url.pathname + url.search + url.hash);
    } catch {}
    app.applyHostTheme();
    if (app.state.view === "mine") app.render();
  }

  function detectThemeChoice() {
    try {
      const p = new URLSearchParams(window.location.search);
      const u = p.get("theme");
      if (u === "light" || u === "dark") return u;
      const saved = localStorage.getItem("morning_mist_theme");
      if (saved === "light" || saved === "dark") return saved;
    } catch {}
    return "auto";
  }

  async function refreshMicPermission() {
    if (!navigator.permissions || !navigator.permissions.query) return;
    try {
      const status = await navigator.permissions.query({ name: "microphone" });
      tm.micPerm = status.state || "unknown";
      status.onchange = () => {
        tm.micPerm = status.state || "unknown";
        updateLiveTelemetry();
      };
    } catch {}
  }

  async function loadCatalog() {
    const data = await app.apiGet("/api/test/catalog");
    tm.catalogData = data;
    const m01Items = data.catalog.warmups.M01.items || [];
    if (!tm.m01SelectedIds.length && m01Items.length) {
      tm.m01SelectedIds = m01Items.slice(0, 10).map((c) => c.id);
    }
    syncSelectionsFromActiveCombo();
  }

  function syncSelectionsFromActiveCombo() {
    const combo = app.state.activeCombo;
    if (!combo || !tm.catalogData) return;
    const w = combo.warmup;
    const p = combo.practice;
    if (w && w.code && tm.catalogData.catalog.warmups[w.code]) {
      tm.warmupCode = w.code;
      if (w.code === "M24" && w.id) tm.m24ItemId = w.id;
      if (w.code === "M02" && w.id && w.id !== "m02-custom") tm.m02ItemId = w.id;
    }
    if (p && p.code && tm.catalogData.catalog.practices[p.code]) {
      tm.practiceCode = p.code;
      if (p.id) tm.practiceItemIds[p.code] = p.id;
    }
  }

  function buildComboRequestBody(persistDailyCombo = false) {
    const practiceOverrides = {};
    if (tm.practiceCode === "M06" && tm.m06CustomKeyword.trim()) {
      practiceOverrides.keyword = tm.m06CustomKeyword.trim();
    }
    if (tm.practiceCode === "M10") {
      if (tm.m10InjectWord.trim()) practiceOverrides.inject_word = tm.m10InjectWord.trim();
      if (tm.m10InjectAtSec !== "" && !Number.isNaN(Number(tm.m10InjectAtSec))) {
        practiceOverrides.inject_at_sec = Number(tm.m10InjectAtSec);
      }
    }
    if (tm.practiceCode === "M19") {
      if (tm.m19InterruptAtSec !== "" && !Number.isNaN(Number(tm.m19InterruptAtSec))) {
        practiceOverrides.interrupt_at_sec = Number(tm.m19InterruptAtSec);
      }
      if (tm.m19Speaker.trim()) practiceOverrides.interrupt_speaker = tm.m19Speaker.trim();
      if (tm.m19Text.trim()) practiceOverrides.interrupt_text = tm.m19Text.trim();
    }

    return {
      warmup_code: tm.warmupCode,
      warmup_item_id: tm.warmupCode === "M24" ? tm.m24ItemId : tm.warmupCode === "M02" ? tm.m02ItemId : null,
      warmup_card_ids: tm.warmupCode === "M01" ? tm.m01SelectedIds : null,
      warmup_interval_ms: tm.warmupCode === "M01" ? tm.m01IntervalMs : null,
      warmup_custom_text: tm.warmupCode === "M02" && tm.m02UseCustom ? tm.m02CustomText : null,
      warmup_custom_title: tm.warmupCode === "M02" && tm.m02UseCustom ? tm.m02CustomTitle : null,
      warmup_target_reps: tm.warmupCode === "M02" ? tm.m02TargetReps : null,
      practice_code: tm.practiceCode,
      practice_item_id: tm.practiceItemIds[tm.practiceCode] || null,
      practice_overrides: practiceOverrides,
      tip_index: tm.tipIndex,
      persist_daily_combo: persistDailyCombo,
    };
  }

  async function buildSelectedCombo(persistDailyCombo = false) {
    const res = await app.apiPostJson("/api/test/build-combo", buildComboRequestBody(persistDailyCombo));
    if (app.state.bootstrap) {
      app.state.bootstrap.daily_combo = res.daily_combo;
      if (persistDailyCombo) {
        app.state.bootstrap.reroll_remaining = res.reroll_remaining;
      }
    }
    app.state.activeCombo = {
      warmup: res.daily_combo.warmup,
      practice: res.daily_combo.practice,
    };
    return res.daily_combo;
  }

  function localSandboxOnly() {
    // Local auto-login sandbox: no real session exists, so the "正式账号"
    // target cannot work; pin the workbench to the isolated sandbox.
    try {
      return !!(window.__iTALK_AUTH__ && window.__iTALK_AUTH__.getSession && window.__iTALK_AUTH__.getSession()?.is_sandbox);
    } catch {
      return false;
    }
  }

  async function enableTestMode({ updateUrl = true } = {}) {
    if (tm.enabled) return;
    tm.enabled = true;
    window.__iTALK_TEST_MODE_ACTIVE__ = true;
    tm.collapsed = false;
    tm.themeChoice = detectThemeChoice();
    try {
      tm.targetUser = sessionStorage.getItem("italk_test_target") === "production" ? "production" : "sandbox";
    } catch {
      tm.targetUser = "sandbox";
    }
    if (localSandboxOnly()) tm.targetUser = "sandbox";
    window.__iTALK_USER_ID__ = tm.targetUser === "production" ? null : "test-sandbox-user";

    document.body.classList.add("is-test-mode");
    applyPhoneWidth(tm.phoneWidth);
    $wb.classList.remove("hidden");
    $fab.classList.add("hidden");
    if (updateUrl) syncUrlTestParam(true);

    refreshMicPermission();
    try {
      // Ensure bootstrap matches active targetUser (sandbox vs production)
      const activeIsSandbox = app.state.bootstrap?.test_mode?.is_sandbox;
      const wantSandbox = tm.targetUser !== "production";
      if (!app.state.bootstrap || activeIsSandbox !== wantSandbox) {
        await app.loadBootstrap(true);
        app.render();
      }
      await loadCatalog();
    } catch (e) {
      app.showToast(`测试模式加载失败：${e.message}`);
    }
    renderWorkbench();
  }

  async function disableTestMode() {
    if (!tm.enabled) return;
    tm.enabled = false;
    window.__iTALK_TEST_MODE_ACTIVE__ = false;
    tm.collapsed = false;
    window.__iTALK_USER_ID__ = null;
    document.body.classList.remove("is-test-mode");
    document.documentElement.style.removeProperty("--test-phone-width");
    $wb.classList.add("hidden");
    $fab.classList.add("hidden");
    syncUrlTestParam(false);
    try {
      await app.loadBootstrap(true);
      await app.switchTab("home");
      app.showToast("已退出测试模式，恢复正式用户数据");
    } catch {}
  }

  function setCollapsed(flag) {
    tm.collapsed = Boolean(flag);
    if (!tm.enabled) return;
    $wb.classList.toggle("hidden", tm.collapsed);
    $fab.classList.toggle("hidden", !tm.collapsed);
    if (!tm.collapsed) {
      renderWorkbench();
    }
  }

  async function switchTargetUser(nextTarget) {
    if (localSandboxOnly()) {
      app.showToast("本地免登录沙盒模式下仅可使用测试沙盒账号");
      return;
    }
    tm.targetUser = nextTarget === "production" ? "production" : "sandbox";
    tm.confirmProdReset = false;
    try {
      sessionStorage.setItem("italk_test_target", tm.targetUser);
    } catch {}
    window.__iTALK_USER_ID__ = tm.targetUser === "production" ? null : "test-sandbox-user";
    app.abortActiveTimers();
    app.closeRewardModal();
    if (app.closePurchaseSheet) app.closePurchaseSheet();
    app.state.warmupResult = null;
    app.state.feedbackData = null;
    await app.loadBootstrap(true);
    await loadCatalog();
    const keepTab = app.state.tab === "weekly" || app.state.tab === "mine" ? app.state.tab : "home";
    await app.switchTab(keepTab);
    app.showToast(
      tm.targetUser === "sandbox" ? "已切换至测试沙盒（零污染）" : "已切换至正式本地账号"
    );
    renderWorkbench();
  }

  /* ========================================================================
     AUDIO CONVERSION (ANY BROWSER-DECODABLE FORMAT -> 16kHz MONO WAV)
     ======================================================================== */

  async function convertLocalFileToWav16k(file) {
    const arrBuf = await file.arrayBuffer();
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      // Fall back to direct upload if already WAV
      if ((file.name || "").toLowerCase().endsWith(".wav")) {
        return { blob: file, durationSec: 15 };
      }
      throw new Error("当前浏览器不支持解码非 WAV 音频文件");
    }
    const ctx = new AudioCtx();
    try {
      const decoded = await ctx.decodeAudioData(arrBuf.slice(0));
      const len = decoded.length;
      const chCount = decoded.numberOfChannels;
      const mono = new Float32Array(len);
      for (let c = 0; c < chCount; c++) {
        const chData = decoded.getChannelData(c);
        for (let i = 0; i < len; i++) mono[i] += chData[i] / chCount;
      }
      const resampled = await app.resampleToTargetRate(mono, decoded.sampleRate, 16000);
      const wavBlob = app.encodeWav16BitMono(resampled, 16000);
      return { blob: wavBlob, durationSec: Math.max(2, Math.round(decoded.duration || 10)) };
    } catch (err) {
      if ((file.name || "").toLowerCase().endsWith(".wav")) {
        return { blob: file, durationSec: Math.max(2, Math.round((file.size - 44) / 32000)) };
      }
      throw new Error(`无法解码音频文件：${err?.message || err}`);
    } finally {
      ctx.close().catch(() => {});
    }
  }

  async function synthesizeWavFromBackend() {
    const res = await fetch("/api/test/synthesize-speech", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(window.__iTALK_USER_ID__ ? { "X-iTALK-User-Id": window.__iTALK_USER_ID__ } : {}),
      },
      body: JSON.stringify({
        text: tm.ttsText,
        lang: tm.ttsLang,
        mode: tm.ttsMode,
        pause_ms: Number(tm.ttsPauseMs) || 0,
      }),
    });
    if (!res.ok) throw new Error((await res.text()) || `HTTP ${res.status}`);
    const engine = res.headers.get("X-iTALK-TTS-Engine") || "wav";
    const blob = await res.blob();
    const durationSec = Math.max(2, Math.round((blob.size - 44) / (16000 * 2)));
    tm.ttsLastEngine = engine;
    if (tm.ttsPreviewUrl) URL.revokeObjectURL(tm.ttsPreviewUrl);
    tm.ttsPreviewUrl = URL.createObjectURL(blob);
    return { blob, durationSec, engine };
  }

  async function injectAudioIntoPipeline(stage, wavBlob, filename, durationSec) {
    const combo = await buildSelectedCombo(false);
    app.closeRewardModal();
    if (stage === "warmup") {
      app.state.warmupResult = null;
      if (app.state.view !== "warmup") app.openFlowView("warmup");
      if (combo.warmup.code === "M01") {
        const iv = combo.warmup.interval_ms || 2500;
        const count = Math.min(combo.warmup.cards.length, Math.max(2, Math.floor((durationSec * 1000) / iv)));
        app.state.cardTimestampsMs = Array.from({ length: count }, (_, i) => i * iv);
      }
      await app.submitWarmupAudio(wavBlob, filename, durationSec);
    } else {
      if (app.state.view !== "practice") app.openFlowView("practice");
      if (combo.practice.code === "M10") {
        app.state.twistEventMs = Math.min(
          Math.max(1500, Math.round(durationSec * 400)),
          (combo.practice.inject_at_sec || 35) * 1000
        );
      }
      if (combo.practice.code === "M19") {
        app.state.interruptEndMs = Math.min(
          Math.max(2000, Math.round(durationSec * 450)),
          (combo.practice.interrupt_at_sec || 32) * 1000
        );
      }
      await app.submitPracticeAudio(wavBlob, filename, durationSec);
    }
    await loadCatalog().catch(() => {});
    renderWorkbench();
  }

  /* ========================================================================
     SMART PRESET SCRIPTS (DYNAMICALLY MATCHING CURRENT SELECTED MODE/ITEM)
     ======================================================================== */

  function getSelectedWarmupItemSummary() {
    const cat = tm.catalogData?.catalog;
    if (!cat) return "";
    if (tm.warmupCode === "M01") {
      const firstId = tm.m01SelectedIds[0];
      const first = cat.warmups.M01.items.find((c) => c.id === firstId) || cat.warmups.M01.items[0];
      return `M01 指物乱叫 · ${tm.m01SelectedIds.length}卡(首:${first?.word || ""})`;
    }
    if (tm.warmupCode === "M24") {
      const item = cat.warmups.M24.items.find((s) => s.id === tm.m24ItemId) || cat.warmups.M24.items[0];
      return `M24 落地收尾 · ${item?.title?.split("·")[0]?.trim() || item?.id}`;
    }
    if (tm.m02UseCustom && tm.m02CustomText.trim()) {
      return `M02 绕口令 · 自定义(${tm.m02TargetReps}遍)`;
    }
    const tw = cat.warmups.M02.items.find((t) => t.id === tm.m02ItemId) || cat.warmups.M02.items[0];
    return `M02 绕口令 · ${tw?.title || tw?.id}`;
  }

  function getSelectedPracticeItemSummary() {
    const cat = tm.catalogData?.catalog;
    if (!cat) return "";
    const meta = cat.practices[tm.practiceCode];
    const item =
      meta?.items.find((i) => i.id === tm.practiceItemIds[tm.practiceCode]) || meta?.items[0];
    if (!item) return tm.practiceCode;
    if (tm.practiceCode === "M06" && tm.m06CustomKeyword.trim()) {
      return `M06 盲盒词 · ${tm.m06CustomKeyword.trim()}`;
    }
    if (tm.practiceCode === "M10") {
      const w = tm.m10InjectWord.trim() || item.inject_word;
      const s = tm.m10InjectAtSec !== "" ? tm.m10InjectAtSec : item.inject_at_sec;
      return `M10 突发词 · ${w} @${s}s`;
    }
    if (tm.practiceCode === "M19") {
      const s = tm.m19InterruptAtSec !== "" ? tm.m19InterruptAtSec : item.interrupt_at_sec;
      return `M19 打断控场 · @${s}s`;
    }
    return `${tm.practiceCode} · ${item.framework || item.keyword || item.title.slice(0, 14)}`;
  }

  function applyScriptPreset(presetKey) {
    const cat = tm.catalogData?.catalog;
    if (!cat) return;

    if (presetKey === "m01_clean") {
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 600;
      tm.ttsText = "大象。火山。卫星。吉他。长城。火箭。菠萝。银河。";
    } else if (presetKey === "m01_forbidden") {
      const firstId = tm.m01SelectedIds[0];
      const first = cat.warmups.M01.items.find((c) => c.id === firstId) || cat.warmups.M01.items[0];
      const fb = (first?.forbidden || ["咖啡"])[0];
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 500;
      tm.ttsText = `${fb}。白云。香蕉。${first?.word || "雨伞"}。月亮。`;
    } else if (presetKey === "m24_pauses") {
      const item = cat.warmups.M24.items.find((s) => s.id === tm.m24ItemId) || cat.warmups.M24.items[0];
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 950;
      tm.ttsText = (item?.sentences || []).join("\n");
    } else if (presetKey === "m02_current") {
      const tw = cat.warmups.M02.items.find((t) => t.id === tm.m02ItemId) || cat.warmups.M02.items[0];
      const txt = tm.m02UseCustom && tm.m02CustomText.trim() ? tm.m02CustomText.trim() : tw?.text || "";
      const reps = tm.m02TargetReps || tw?.target_reps || 3;
      const isEn = /^[A-Za-z0-9\s.,!?'"-]+$/.test(txt);
      tm.ttsLang = isEn ? "en" : "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 400;
      tm.ttsText = Array.from({ length: reps }, () => txt).join("\n");
    } else if (presetKey === "zh_redcard") {
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 700;
      tm.ttsText =
        "不好意思我有点紧张，那个其实我们这个新项目吧，目前整体进度已经完成了百分之八十。\n" +
        "然后呢，核心卡点是在支付接口联调这里，可能会影响周五的灰度发布。\n" +
        "因此我建议今天下午由研发团队先协助确认联调排期，确保我们本周五顺利上线。";
    } else if (presetKey === "zh_clean") {
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 750;
      tm.ttsText =
        "先说核心结论：本阶段交付已经达到百分之八十五，主流程全部通过验收。\n" +
        "这件事最关键的价值，在于能让跨团队同步耗时直接减少一半，避免周五上线前返工。\n" +
        "下一步请后端同学今天下午三点前锁定联调窗口，明早我们一起做最终回归测试。";
    } else if (presetKey === "zh_m10") {
      const m10Item =
        cat.practices.M10.items.find((i) => i.id === tm.practiceItemIds.M10) || cat.practices.M10.items[0];
      const word = tm.m10InjectWord.trim() || m10Item?.inject_word || "咖啡杯";
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 700;
      tm.ttsText =
        "高效推进目标的关键，在于把复杂任务拆解成可见的小节奏。\n" +
        `就像桌上的${word}一样，它提醒我们每天给自己留出固定的聚焦时间，而不是被零散消息打断。\n` +
        "所以从明天开始，先用三十分钟完成当天最重要的一件事，再处理协作回复。";
    } else if (presetKey === "zh_m19") {
      tm.ttsLang = "zh";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 750;
      tm.ttsText =
        "这次新版方案的核心目标，是把首屏理解成本降低一半，让新用户三十秒就能上手。\n" +
        "你刚才提出的排期和预算担忧非常关键，也就是说你最担心的是研发投入会不会挤压现有主线需求。\n" +
        "针对这一点我们已经把首期范围缩减为轻量验证版，只需两天开发，现在我们继续看预期收益与验收指标。";
    } else if (presetKey === "en_bilingual") {
      tm.ttsLang = "en";
      tm.ttsMode = "sapi";
      tm.ttsPauseMs = 650;
      tm.ttsText =
        "Sorry, um, I am a little nervous and I did not really prepare for this.\n" +
        "Like, right now our mobile app redesign is about eighty percent complete.\n" +
        "Uh, the main blocker is, you know, the payment gateway integration, which could delay Friday's launch.\n" +
        "Therefore, today I need the backend team to confirm the API testing schedule by four PM so we can ship cleanly on Friday.";
    }
    renderWorkbench();
  }

  /* ========================================================================
     LIVE STATUS INCREMENTAL UPDATE (NEVER STEALS INPUT FOCUS)
     ======================================================================== */

  function viewLabel() {
    const v = app.state.view;
    const wCode = app.state.activeCombo?.warmup?.code || "";
    const pCode = app.state.activeCombo?.practice?.code || "";
    if (v === "home") return "首页 Home";
    if (v === "warmup") return `热身 ${wCode}`;
    if (v === "practice") return `实战 ${pCode}`;
    if (v === "feedback") return "反馈 Feedback";
    if (v === "weekly") return "周复盘 Weekly";
    if (v === "mine") return "我的 Mine";
    return v;
  }

  function updateLiveTelemetry() {
    if (!tm.enabled) return;
    const $live = document.getElementById("tw-live-status");
    if ($live) {
      const rec = app.state.recording;
      const paused = app.state.pausedForInterrupt;
      const dotCls = rec ? "is-rec" : "is-ok";
      const recText = rec
        ? paused
          ? `插话暂停中 (${app.state.elapsedSec}s)`
          : `录音中 ${app.state.elapsedSec}s`
        : "空闲";
      $live.innerHTML = `<span class="tw-live-dot ${dotCls}"></span><span>${esc(viewLabel())} · ${esc(recText)}</span>`;
    }

    const $recPanel = document.getElementById("tw-rec-telemetry");
    if ($recPanel) {
      const rec = app.state.recording;
      const pr = app.state.activeCombo?.practice;
      const canTriggerM10 = rec && app.state.view === "practice" && pr?.code === "M10" && !app.state.twistTriggered;
      const canTriggerM19 = rec && app.state.view === "practice" && pr?.code === "M19" && !app.state.interruptTriggered;
      const micMap = { granted: "已授权", prompt: "待询问", denied: "已拒绝", unknown: "未知" };
      $recPanel.innerHTML = `
        <div class="tw-kv-grid">
          <div class="tw-kv">
            <span class="tw-kv-label">麦克风权限</span>
            <span class="tw-kv-val">${micMap[tm.micPerm] || tm.micPerm}</span>
          </div>
          <div class="tw-kv">
            <span class="tw-kv-label">当前状态</span>
            <span class="tw-kv-val tabular">${rec ? (app.state.pausedForInterrupt ? "AI插话中" : `录音中 ${app.state.elapsedSec}s`) : "未录音"}</span>
          </div>
          <div class="tw-kv">
            <span class="tw-kv-label">M01 闪卡进度</span>
            <span class="tw-kv-val tabular">第 ${(app.state.cardIndex || 0) + 1} 张 · ${app.state.cardTimestampsMs.length} 戳</span>
          </div>
          <div class="tw-kv">
            <span class="tw-kv-label">动态事件状态</span>
            <span class="tw-kv-val">${
              app.state.twistTriggered
                ? `M10 已触发 (${Math.round((app.state.twistEventMs || 0) / 1000)}s)`
                : app.state.interruptTriggered
                  ? "M19 已触发"
                  : "未触发"
            }</span>
          </div>
        </div>
        <div class="tw-btn-row" style="margin-top:8px;">
          <button id="tw-remote-trigger" class="tw-btn is-flex" type="button" ${canTriggerM10 || canTriggerM19 ? "" : "disabled"}>
            ⚡ 立即触发${pr?.code === "M19" ? "打断插话" : "突发词"}
          </button>
          <button id="tw-remote-stop" class="tw-btn is-danger is-flex" type="button" ${rec ? "" : "disabled"}>
            ⏹ 停止并提交录音
          </button>
        </div>
      `;
      const trigBtn = document.getElementById("tw-remote-trigger");
      if (trigBtn) {
        trigBtn.onclick = () => {
          if (canTriggerM10) app.fireM10Twist(pr);
          if (canTriggerM19) app.fireM19Interrupt(pr);
          updateLiveTelemetry();
        };
      }
      const stopBtn = document.getElementById("tw-remote-stop");
      if (stopBtn) {
        stopBtn.onclick = async () => {
          if (!app.state.recording) return;
          if (app.state.view === "warmup") await app.finishWarmupRecording();
          else if (app.state.view === "practice") await app.finishPracticeRecording();
          updateLiveTelemetry();
        };
      }
    }
  }

  /* ========================================================================
     RENDER WORKBENCH TABS
     ======================================================================== */

  function renderHeader() {
    const isSandbox = tm.targetUser === "sandbox";
    const lockedSandbox = localSandboxOnly();
    return `
      <header class="tw-header">
        <div class="tw-head-row">
          <div class="tw-title-group">
            <span class="tw-badge-mode">TEST MODE · 测试台</span>
            <button id="tw-quick-env" class="tw-badge-env ${isSandbox ? "" : "is-prod"}" type="button" title="${lockedSandbox ? "本地免登录沙盒模式：固定测试沙盒" : "点击切换测试沙盒 / 正式账号"}" ${lockedSandbox ? "disabled" : ""}>
              ${isSandbox ? (lockedSandbox ? "本地免登录沙盒" : "沙盒隔离") : "正式数据"}
            </button>
          </div>
          <div class="tw-head-controls">
            <button id="tw-collapse" class="tw-mini-btn" type="button" title="收起控制台，独享手机视图">收起</button>
            <button id="tw-exit" class="tw-mini-btn is-danger" type="button" title="退出测试模式并恢复正式用户视图">退出</button>
          </div>
        </div>

        <div class="tw-status-strip">
          <div id="tw-live-status" class="tw-status-left">
            <span class="tw-live-dot is-ok"></span>
            <span>${esc(viewLabel())} · 空闲</span>
          </div>
          <div class="tw-status-right">
            <div class="tw-pill-group" title="切换界面昼/夜主题">
              ${[
                ["light", "亮"],
                ["dark", "暗"],
                ["auto", "系统"],
              ]
                .map(
                  ([k, label]) =>
                    `<button class="tw-seg-btn ${tm.themeChoice === k ? "is-active" : ""}" data-tw-theme="${k}" type="button">${label}</button>`
                )
                .join("")}
            </div>
            <div class="tw-pill-group" title="切换手机壳模拟宽度">
              ${[420, 390, 375]
                .map(
                  (w) =>
                    `<button class="tw-seg-btn tabular ${tm.phoneWidth === w ? "is-active" : ""}" data-tw-width="${w}" type="button">${w}</button>`
                )
                .join("")}
            </div>
          </div>
        </div>
      </header>
      <nav class="tw-tabs" aria-label="测试台标签页">
        ${[
          ["modes", "题库与模式"],
          ["audio", "语音与模拟"],
          ["inspect", "诊断检视"],
          ["sandbox", "沙盒数据"],
        ]
          .map(
            ([id, label]) =>
              `<button class="tw-tab-btn ${tm.tab === id ? "is-active" : ""}" data-tw-tab="${id}" type="button">${label}</button>`
          )
          .join("")}
      </nav>
    `;
  }

  function renderModesTab() {
    const cat = tm.catalogData?.catalog;
    if (!cat) {
      return `<div class="tw-card"><p class="tw-sub">正在加载完整题库…</p></div>`;
    }
    const wMeta = cat.warmups[tm.warmupCode];
    const pMeta = cat.practices[tm.practiceCode];
    const pSelectedId = tm.practiceItemIds[tm.practiceCode] || pMeta.items[0]?.id;
    const pSelectedItem = pMeta.items.find((i) => i.id === pSelectedId) || pMeta.items[0];

    let warmupPoolHtml = "";
    if (tm.warmupCode === "M01") {
      const orderMap = new Map();
      tm.m01SelectedIds.forEach((id, idx) => orderMap.set(id, idx + 1));
      warmupPoolHtml = `
        <div class="tw-field-row" style="justify-content:space-between;">
          <div class="tw-chip-wrap">
            <button id="tw-m01-all" class="tw-chip" type="button">全选(${wMeta.items.length})</button>
            <button id="tw-m01-def" class="tw-chip" type="button">默认前10</button>
            <button id="tw-m01-shuffle" class="tw-chip" type="button">随机洗牌</button>
          </div>
          <div class="tw-chip-wrap" title="闪卡自动切换间隔">
            ${[1200, 2500, 4000]
              .map(
                (ms) =>
                  `<button class="tw-chip tabular ${tm.m01IntervalMs === ms ? "is-active" : ""}" data-m01-iv="${ms}" type="button">${ms / 1000}s</button>`
              )
              .join("")}
          </div>
        </div>
        <div class="tw-m01-grid">
          ${wMeta.items
            .map((card) => {
              const ord = orderMap.get(card.id);
              const selected = Boolean(ord);
              return `
                <div class="tw-m01-card ${selected ? "is-selected" : ""}" data-m01-toggle="${esc(card.id)}">
                  <div class="tw-m01-head">
                    <span class="tw-m01-word"><span>${card.emoji}</span>${esc(card.word)}</span>
                    ${selected ? `<span class="tw-m01-order tabular">#${ord}</span>` : `<span class="tw-tag">未选</span>`}
                  </div>
                  <div class="tw-m01-forbidden" title="禁用原词：${esc(card.forbidden.join(" / "))}">
                    禁词：${esc(card.forbidden.join("、"))}
                  </div>
                  <div class="tw-m01-actions">
                    <span class="tw-sub">${esc(card.id)}</span>
                    <button class="tw-link-btn" data-m01-first="${esc(card.id)}" type="button">设为首张</button>
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      `;
    } else if (tm.warmupCode === "M24") {
      warmupPoolHtml = `
        <div class="tw-item-list">
          ${wMeta.items
            .map((s) => {
              const sel = s.id === tm.m24ItemId;
              return `
                <button class="tw-item-card ${sel ? "is-selected" : ""}" data-m24-pick="${esc(s.id)}" type="button">
                  <div class="tw-item-top">
                    <span class="tw-item-title">${esc(s.title)}</span>
                    <span class="tw-tag ${sel ? "is-terra" : ""}">${esc(s.id)} · ${s.sentences.length} 句</span>
                  </div>
                  <ol class="tw-sentences-preview">
                    ${s.sentences.map((line) => `<li>${esc(line)}</li>`).join("")}
                  </ol>
                </button>
              `;
            })
            .join("")}
        </div>
      `;
    } else {
      warmupPoolHtml = `
        <div class="tw-item-list">
          ${wMeta.items
            .map((t) => {
              const sel = !tm.m02UseCustom && t.id === tm.m02ItemId;
              return `
                <button class="tw-item-card ${sel ? "is-selected" : ""}" data-m02-pick="${esc(t.id)}" type="button">
                  <div class="tw-item-top">
                    <span class="tw-item-title">[${t.lang === "en" ? "EN" : "中"}] ${esc(t.title)}</span>
                    <span class="tw-tag ${sel ? "is-terra" : ""}">${esc(t.id)} · 连读 ${t.target_reps} 遍</span>
                  </div>
                  <div class="tw-item-desc">${esc(t.text)}</div>
                </button>
              `;
            })
            .join("")}
        </div>
        <div class="tw-card" style="padding:10px 11px;background:var(--bg-side);border-style:dashed;">
          <div class="tw-section-head">
            <label style="display:inline-flex;align-items:center;gap:6px;font-weight:700;cursor:pointer;">
              <input id="tw-m02-custom-chk" type="checkbox" ${tm.m02UseCustom ? "checked" : ""} />
              使用自定义绕口令（支持中/英双语测试）
            </label>
            <button id="tw-m02-fill-en" class="tw-link-btn" type="button">填入英文例句</button>
          </div>
          ${
            tm.m02UseCustom
              ? `
            <div class="tw-field-row">
              <div class="tw-field">
                <label class="tw-label">标题</label>
                <input id="tw-m02-custom-title" class="tw-input" value="${esc(tm.m02CustomTitle)}" />
              </div>
              <div class="tw-field" style="max-width:96px;">
                <label class="tw-label">目标遍数</label>
                <input id="tw-m02-target-reps" class="tw-input tabular" type="number" min="1" max="6" value="${tm.m02TargetReps}" />
              </div>
            </div>
            <div class="tw-field">
              <label class="tw-label">绕口令内容</label>
              <input id="tw-m02-custom-text" class="tw-input" value="${esc(tm.m02CustomText)}" />
            </div>
          `
              : ""
          }
        </div>
      `;
    }

    let practiceOverridesHtml = "";
    if (tm.practiceCode === "M06") {
      practiceOverridesHtml = `
        <div class="tw-field" style="margin-top:4px;">
          <label class="tw-label">自定义盲盒词（留空则使用所选题目原词）</label>
          <input id="tw-m06-kw" class="tw-input" placeholder="例如：一只复古怀表 / 暴雨后的地铁口" value="${esc(tm.m06CustomKeyword)}" />
        </div>
      `;
    } else if (tm.practiceCode === "M10") {
      const suggestions = cat.inject_word_suggestions || [];
      const curWord = tm.m10InjectWord || pSelectedItem?.inject_word || "";
      const curSec = tm.m10InjectAtSec !== "" ? tm.m10InjectAtSec : pSelectedItem?.inject_at_sec || 35;
      practiceOverridesHtml = `
        <div class="tw-card" style="padding:10px 11px;background:var(--bg-side);border-style:dashed;">
          <div class="tw-field-row">
            <div class="tw-field">
              <label class="tw-label">突发注入词（当前：${esc(curWord)}）</label>
              <input id="tw-m10-word" class="tw-input" placeholder="${esc(pSelectedItem?.inject_word || "咖啡杯")}" value="${esc(tm.m10InjectWord)}" />
            </div>
            <div class="tw-field" style="max-width:110px;">
              <label class="tw-label">触发秒数 (${curSec}s)</label>
              <input id="tw-m10-sec" class="tw-input tabular" type="number" min="3" max="80" placeholder="${pSelectedItem?.inject_at_sec || 35}" value="${esc(tm.m10InjectAtSec)}" />
            </div>
          </div>
          <div class="tw-chip-wrap">
            ${[5, 10, 35]
              .map(
                (s) =>
                  `<button class="tw-chip tabular ${Number(curSec) === s ? "is-active" : ""}" data-m10-sec="${s}" type="button">${s}s${s === 35 ? "(默认)" : "快测"}</button>`
              )
              .join("")}
          </div>
          <div class="tw-chip-wrap">
            ${suggestions
              .map(
                (w) =>
                  `<button class="tw-chip ${curWord === w ? "is-active" : ""}" data-m10-word="${esc(w)}" type="button">${esc(w)}</button>`
              )
              .join("")}
          </div>
        </div>
      `;
    } else if (tm.practiceCode === "M19") {
      const curSec = tm.m19InterruptAtSec !== "" ? tm.m19InterruptAtSec : pSelectedItem?.interrupt_at_sec || 32;
      practiceOverridesHtml = `
        <div class="tw-card" style="padding:10px 11px;background:var(--bg-side);border-style:dashed;">
          <div class="tw-field-row">
            <div class="tw-field">
              <label class="tw-label">插话人称呼（留空用默认）</label>
              <input id="tw-m19-speaker" class="tw-input" placeholder="${esc(pSelectedItem?.interrupt_speaker || "")}" value="${esc(tm.m19Speaker)}" />
            </div>
            <div class="tw-field" style="max-width:110px;">
              <label class="tw-label">插话秒数 (${curSec}s)</label>
              <input id="tw-m19-sec" class="tw-input tabular" type="number" min="3" max="80" placeholder="${pSelectedItem?.interrupt_at_sec || 32}" value="${esc(tm.m19InterruptAtSec)}" />
            </div>
          </div>
          <div class="tw-chip-wrap">
            ${[5, 10, 32]
              .map(
                (s) =>
                  `<button class="tw-chip tabular ${Number(curSec) === s ? "is-active" : ""}" data-m19-sec="${s}" type="button">${s}s${s === 32 ? "(默认)" : "快测"}</button>`
              )
              .join("")}
          </div>
          <div class="tw-field">
            <label class="tw-label">插话文案覆盖（留空用默认）</label>
            <input id="tw-m19-text" class="tw-input" placeholder="${esc(pSelectedItem?.interrupt_text || "")}" value="${esc(tm.m19Text)}" />
          </div>
        </div>
      `;
    }

    return `
      <!-- Selected Combo Quick Launch -->
      <section class="tw-card is-accent tw-combo-banner">
        <div class="tw-section-head">
          <span class="tw-section-title">当前已选测试组合</span>
          <button id="tw-pick-random" class="tw-mini-btn" type="button">🎲 随机抽一组</button>
        </div>
        <div class="tw-combo-pair">
          <span class="tw-tag is-terra">${esc(getSelectedWarmupItemSummary())}</span>
          <span>→</span>
          <span class="tw-tag is-terra">${esc(getSelectedPracticeItemSummary())}</span>
        </div>
        <div class="tw-btn-row">
          <button id="tw-launch-home" class="tw-btn is-primary is-flex" type="button">应用到首页（完整串行）</button>
          <button id="tw-launch-warmup" class="tw-btn" type="button">直达热身</button>
          <button id="tw-launch-practice" class="tw-btn" type="button">直达实战</button>
        </div>
      </section>

      <!-- Module 1: 30s Warm-ups -->
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">模块一 · 30s 热身模式与随机词库</h3>
        </div>
        <p class="tw-sub">${esc(wMeta.goal)}</p>
        <div class="tw-mode-pills">
          ${cat.warmup_order
            .map((code) => {
              const m = cat.warmups[code];
              return `
                <button class="tw-mode-pill ${tm.warmupCode === code ? "is-active" : ""}" data-wcode="${code}" type="button">
                  <code>${code}</code> ${esc(m.name)} (${m.items.length})
                </button>
              `;
            })
            .join("")}
        </div>
        ${warmupPoolHtml}
      </section>

      <!-- Module 2: 90s Practices -->
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">模块二 · 90s 实战模式与题库选项</h3>
        </div>
        <p class="tw-sub">${esc(pMeta.goal)}</p>
        <div class="tw-mode-pills">
          ${cat.practice_order
            .map((code) => {
              const m = cat.practices[code];
              return `
                <button class="tw-mode-pill ${tm.practiceCode === code ? "is-active" : ""}" data-pcode="${code}" type="button">
                  <code>${code}</code> ${esc(m.name)} (${m.items.length})
                </button>
              `;
            })
            .join("")}
        </div>
        <div class="tw-item-list">
          ${pMeta.items
            .map((item) => {
              const sel = item.id === pSelectedId;
              return `
                <button class="tw-item-card ${sel ? "is-selected" : ""}" data-pitem="${esc(item.id)}" type="button">
                  <div class="tw-item-top">
                    <span class="tw-item-title">${esc(item.title)}</span>
                    <span class="tw-tag ${sel ? "is-terra" : ""}">${esc(item.id)}</span>
                  </div>
                  <div class="tw-item-desc">${esc(item.prompt)}</div>
                  <div class="tw-roadsigns">
                    ${item.framework ? `<span class="tw-tag is-sage">${esc(item.framework)}</span>` : ""}
                    ${item.inject_word ? `<span class="tw-tag is-gold">⚡ 突发词：${esc(item.inject_word)} @${item.inject_at_sec}s</span>` : ""}
                    ${item.interrupt_speaker ? `<span class="tw-tag is-gold">💬 ${esc(item.interrupt_speaker)} @${item.interrupt_at_sec}s</span>` : ""}
                    ${(item.roadsigns || []).map((r) => `<span class="tw-tag">${esc(r.label)}</span>`).join("")}
                  </div>
                </button>
              `;
            })
            .join("")}
        </div>
        ${practiceOverridesHtml}
      </section>

      <!-- Daily Tips Pool -->
      <details class="tw-card">
        <summary class="tw-section-title" style="cursor:pointer;">
          每日表达贴士库（共 ${cat.daily_tips.length} 条 · ${tm.tipIndex === null ? "跟随当日" : `已选第 ${tm.tipIndex + 1} 条`}）
        </summary>
        <div class="tw-item-list" style="margin-top:8px;">
          ${cat.daily_tips
            .map(
              (tip, idx) => `
            <button class="tw-item-card ${tm.tipIndex === idx ? "is-selected" : ""}" data-tip-pick="${idx}" type="button">
              <div class="tw-item-top">
                <span class="tw-item-title">贴士 #${idx + 1}</span>
                ${tm.tipIndex === idx ? '<span class="tw-tag is-terra">已选</span>' : ""}
              </div>
              <div class="tw-item-desc">${esc(tip)}</div>
            </button>
          `
            )
            .join("")}
        </div>
      </details>
    `;
  }

  function renderAudioTab() {
    return `
      <!-- Live Recording Remote -->
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">实时录音监控与事件遥控</h3>
          <span class="tw-sub">不影响手机壳内部交互</span>
        </div>
        <div id="tw-rec-telemetry"></div>
      </section>

      <!-- Speech Synthesis End-to-End Injection -->
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">免麦语音合成 → 走真实后端全链路</h3>
          <span class="tw-tag is-sage">真 DSP + 真 AI</span>
        </div>
        <p class="tw-sub">一键按当前所选题目填充台词，服务端合成 16kHz WAV 后通过用户版同一接口提交分析。</p>

        <div class="tw-label">热身测试台词预设</div>
        <div class="tw-chip-wrap">
          <button class="tw-chip" data-script="m01_clean" type="button">M01 无关词</button>
          <button class="tw-chip" data-script="m01_forbidden" type="button">M01 命中禁用词</button>
          <button class="tw-chip" data-script="m24_pauses" type="button">M24 当前句组+950ms停顿</button>
          <button class="tw-chip" data-script="m02_current" type="button">M02 连读当前绕口令</button>
        </div>

        <div class="tw-label">实战测试台词预设</div>
        <div class="tw-chip-wrap">
          <button class="tw-chip" data-script="zh_redcard" type="button">中文 · 红牌+填充词</button>
          <button class="tw-chip" data-script="zh_clean" type="button">中文 · 高分结构</button>
          <button class="tw-chip" data-script="zh_m10" type="button">M10 融入突发词</button>
          <button class="tw-chip" data-script="zh_m19" type="button">M19 复述控场</button>
          <button class="tw-chip" data-script="en_bilingual" type="button">英文 · WPM+Fillers</button>
        </div>

        <div class="tw-field">
          <label class="tw-label">待合成语音台词（可自由编辑，换行可插停顿）</label>
          <textarea id="tw-tts-text" class="tw-textarea">${esc(tm.ttsText)}</textarea>
        </div>

        <div class="tw-field-row">
          <div class="tw-field">
            <label class="tw-label">语种</label>
            <select id="tw-tts-lang" class="tw-select">
              <option value="zh" ${tm.ttsLang === "zh" ? "selected" : ""}>中文 (zh)</option>
              <option value="en" ${tm.ttsLang === "en" ? "selected" : ""}>英文 (en)</option>
            </select>
          </div>
          <div class="tw-field">
            <label class="tw-label">合成源</label>
            <select id="tw-tts-mode" class="tw-select">
              <option value="sapi" ${tm.ttsMode === "sapi" ? "selected" : ""}>系统人声 (SAPI)</option>
              <option value="cadence" ${tm.ttsMode === "cadence" ? "selected" : ""}>纯节奏声波 (DSP)</option>
            </select>
          </div>
          <div class="tw-field" style="max-width:105px;">
            <label class="tw-label">句间停顿(ms)</label>
            <input id="tw-tts-pause" class="tw-input tabular" type="number" min="0" max="2500" step="100" value="${tm.ttsPauseMs}" />
          </div>
        </div>

        <div class="tw-btn-row">
          <button id="tw-tts-preview-btn" class="tw-btn" type="button" ${tm.ttsBusy ? "disabled" : ""}>
            ${tm.ttsBusy ? "合成中…" : "🔊 合成试听"}
          </button>
          <button id="tw-tts-run-warmup" class="tw-btn is-primary is-flex" type="button" ${tm.ttsBusy ? "disabled" : ""}>
            提交当前热身 (${tm.warmupCode})
          </button>
          <button id="tw-tts-run-practice" class="tw-btn is-sage is-flex" type="button" ${tm.ttsBusy ? "disabled" : ""}>
            提交当前实战 (${tm.practiceCode})
          </button>
        </div>

        ${
          tm.ttsPreviewUrl
            ? `
          <div>
            <div class="tw-sub" style="margin-bottom:4px;">最近合成音频（引擎：${esc(tm.ttsLastEngine)}）</div>
            <audio class="tw-audio" controls src="${tm.ttsPreviewUrl}"></audio>
          </div>
        `
            : ""
        }
      </section>

      <!-- Local Audio Upload -->
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">本地音频文件直传实测</h3>
          <span class="tw-sub">自动转 16kHz WAV</span>
        </div>
        <p class="tw-sub">支持选择 .wav / .mp3 / .m4a / .webm / .ogg，浏览器本地重采样后直接送入用户版评估接口。</p>
        <input id="tw-upload-file" class="tw-input" type="file" accept="audio/*,.wav,.mp3,.m4a,.webm,.ogg" />
        <div class="tw-btn-row">
          <button id="tw-upload-warmup" class="tw-btn is-flex" type="button" ${tm.uploadBusy ? "disabled" : ""}>
            上传并分析热身 (${tm.warmupCode})
          </button>
          <button id="tw-upload-practice" class="tw-btn is-primary is-flex" type="button" ${tm.uploadBusy ? "disabled" : ""}>
            上传并分析实战 (${tm.practiceCode})
          </button>
        </div>
      </section>

      <!-- Zero-API UI State Preview -->
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">零 API 成本 · UI 状态快览</h3>
          <span class="tw-tag">秒验界面与弹窗</span>
        </div>
        <p class="tw-sub">直接调用用户版真实渲染函数，无需等待大模型即可验收各状态页面、弹窗与红牌样式。</p>
        <div class="tw-btn-row">
          <button class="tw-btn" data-preview="warmup_reward" type="button">热身奖励弹窗</button>
          <button class="tw-btn" data-preview="feedback_clean" type="button">反馈页 · 纯净高分</button>
          <button class="tw-btn" data-preview="feedback_redcard" type="button">反馈页 · 气场红牌</button>
          <button class="tw-btn" data-preview="xp_modal" type="button">闭环 XP 弹窗</button>
          <button class="tw-btn" data-preview="ach_modal" type="button">金色成就弹窗</button>
          <button class="tw-btn" data-preview="analyzing" type="button">等待倒计时环(3s)</button>
          <button class="tw-btn" data-preview="mic_error" type="button">麦克风权限异常卡</button>
          <button class="tw-btn is-danger" data-preview="clear" type="button">清除模拟状态</button>
        </div>
      </section>
    `;
  }

  function renderInspectTab() {
    const models = tm.catalogData?.models || app.state.bootstrap?.models || {};
    const lat = app.state.bootstrap?.latency_model || tm.catalogData?.latency_model || {};
    const la = tm.lastAnalysis;

    let analysisHtml = `
      <section class="tw-card">
        <h3 class="tw-section-title">最近一次分析深度检视</h3>
        <p class="tw-sub">完成一次热身或实战提交（真录、上传或合成语音）后，这里将展示声学 DSP、句段对齐、切片吸附边界与完整原始 JSON。</p>
      </section>
    `;

    if (la && la.data) {
      const d = la.data;
      if (la.stage === "warmup") {
        const ac = d.acoustics || {};
        const met = d.metrics || {};
        analysisHtml = `
          <section class="tw-card">
            <div class="tw-section-head">
              <h3 class="tw-section-title">热身分析报告 · ${esc(d.warmup_type)}</h3>
              <span class="tw-tag is-terra tabular">${d.elapsed_ms ?? "-"} ms（预估 ${la.estimatedSec ?? "-"}s）</span>
            </div>
            <div class="tw-kv-grid">
              <div class="tw-kv"><span class="tw-kv-label">评分 / 经验</span><span class="tw-kv-val tabular">${d.score} 分 / +${d.gain || 0} XP</span></div>
              <div class="tw-kv"><span class="tw-kv-label">ASR 引擎</span><span class="tw-kv-val">${esc(d.asr_engine || "-")}</span></div>
              <div class="tw-kv"><span class="tw-kv-label">音频 / 有效发声</span><span class="tw-kv-val tabular">${((ac.duration_ms || 0) / 1000).toFixed(1)}s / ${((ac.effective_speech_ms || 0) / 1000).toFixed(1)}s</span></div>
              <div class="tw-kv"><span class="tw-kv-label">关键指标</span><span class="tw-kv-val">${esc(d.highlight_metric || JSON.stringify(met))}</span></div>
            </div>
            <div class="tw-sub">原始转写：${esc(d.transcript || "（空）")}</div>
            <details>
              <summary class="tw-label" style="cursor:pointer;">查看完整响应 JSON</summary>
              <button id="tw-copy-json" class="tw-mini-btn" type="button" style="margin-top:6px;">复制 JSON</button>
              <pre class="tw-json-pre">${esc(JSON.stringify(d, null, 2))}</pre>
            </details>
          </section>
        `;
      } else {
        const ac = d.acoustic_summary || {};
        const fb = d.ai_feedback || {};
        const rd = d.rule_diagnostics || {};
        const hi = fb.clips?.highlight || {};
        const imp = fb.clips?.improve || {};
        const hiSet = new Set(hi.sentence_ids || []);
        const impSet = new Set(imp.sentence_ids || []);
        const redId = fb.pre_apology_alert?.triggered ? fb.pre_apology_alert.sentence_id : null;
        const sents = d.sentences || [];

        analysisHtml = `
          <section class="tw-card">
            <div class="tw-section-head">
              <h3 class="tw-section-title">实战 DSP & 规则检视 · ${esc(d.practice_type)}</h3>
              <span class="tw-tag is-sage tabular">${d.elapsed_ms ?? "-"} ms（预估 ${la.estimatedSec ?? "-"}s）</span>
            </div>
            <div class="tw-kv-grid">
              <div class="tw-kv"><span class="tw-kv-label">语种 / 净语速</span><span class="tw-kv-val tabular">${esc(ac.language || "zh")} · ${ac.speech_rate_cpm || 0} ${esc(ac.speech_rate_unit || "")}</span></div>
              <div class="tw-kv"><span class="tw-kv-label">总长 / 有效发声</span><span class="tw-kv-val tabular">${ac.duration_s || 0}s / ${ac.effective_speech_s || 0}s</span></div>
              <div class="tw-kv"><span class="tw-kv-label">有效停顿</span><span class="tw-kv-val tabular">${ac.valid_pause_count ?? 0} 处 (${Math.round((ac.valid_pause_ratio || 0) * 100)}%)</span></div>
              <div class="tw-kv"><span class="tw-kv-label">基频 F0 / RMS CV</span><span class="tw-kv-val tabular">${ac.f0_median_hz || 0}Hz · IQR ${ac.f0_iqr_hz || 0} · CV ${ac.rms_cv || 0}</span></div>
              <div class="tw-kv"><span class="tw-kv-label">填充词命中</span><span class="tw-kv-val">${ac.filler_words_count || 0} 次 ${ac.filler_details?.length ? `(${esc(ac.filler_details.join("、"))})` : ""}</span></div>
              <div class="tw-kv"><span class="tw-kv-label">时间戳源 / VAD段</span><span class="tw-kv-val">${esc(rd.timestamp_source || "-")} · ${rd.vad_speech_segments_count ?? "-"} 语音 / ${rd.vad_pause_gaps_count ?? "-"} 停顿</span></div>
              <div class="tw-kv"><span class="tw-kv-label">高光切片吸附范围</span><span class="tw-kv-val tabular">${hi.start_ms ?? "-"}–${hi.end_ms ?? "-"}ms (${hi.duration_s ?? "-"}s)</span></div>
              <div class="tw-kv"><span class="tw-kv-label">优化切片吸附范围</span><span class="tw-kv-val tabular">${imp.start_ms ?? "-"}–${imp.end_ms ?? "-"}ms (${imp.duration_s ?? "-"}s)</span></div>
            </div>

            <div class="tw-label" style="margin-top:4px;">音文句段对齐明细（共 ${sents.length} 句）</div>
            <div style="overflow-x:auto;">
              <table class="tw-align-table">
                <thead>
                  <tr><th>#</th><th>时间窗</th><th>标签</th><th>逐字文本</th></tr>
                </thead>
                <tbody>
                  ${sents
                    .map((s) => {
                      const isHi = hiSet.has(s.id);
                      const isImp = impSet.has(s.id);
                      const isRed = redId === s.id;
                      const rowCls = isHi ? "is-hi" : isImp ? "is-imp" : "";
                      const badges = [
                        isHi ? '<span class="tw-tag is-sage">高光</span>' : "",
                        isImp ? '<span class="tw-tag is-gold">优化</span>' : "",
                        isRed ? '<span class="tw-tag is-danger">红牌</span>' : "",
                      ]
                        .filter(Boolean)
                        .join(" ");
                      return `
                        <tr class="${rowCls}">
                          <td class="tabular">${s.id}</td>
                          <td class="tabular" style="white-space:nowrap;">${s.start_s}s–${s.end_s}s</td>
                          <td style="white-space:nowrap;">${badges || '<span class="tw-sub">-</span>'}</td>
                          <td>${esc(s.text)}</td>
                        </tr>
                      `;
                    })
                    .join("")}
                </tbody>
              </table>
            </div>

            <details>
              <summary class="tw-label" style="cursor:pointer;">查看完整响应 JSON</summary>
              <button id="tw-copy-json" class="tw-mini-btn" type="button" style="margin-top:6px;">复制 JSON</button>
              <pre class="tw-json-pre">${esc(JSON.stringify(d, null, 2))}</pre>
            </details>
          </section>
        `;
      }
    }

    return `
      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">模型配置与耗时校准（EWMA）</h3>
          <button id="tw-refresh-diag" class="tw-mini-btn" type="button">刷新</button>
        </div>
        <div class="tw-kv-grid">
          <div class="tw-kv">
            <span class="tw-kv-label">[ASR] 生效转写引擎</span>
            <span class="tw-kv-val">${esc(models.asr?.active_engine || "-")}</span>
          </div>
          <div class="tw-kv">
            <span class="tw-kv-label">[OMNI] 多模态音频</span>
            <span class="tw-kv-val">${models.omni?.configured ? "✅" : "⏳"} ${esc(models.omni?.model || "-")}</span>
          </div>
          <div class="tw-kv">
            <span class="tw-kv-label">[TEXT] 结构化评估</span>
            <span class="tw-kv-val">${models.text?.configured ? "✅" : "⏳"} ${esc(models.text?.model || "-")}</span>
          </div>
          <div class="tw-kv">
            <span class="tw-kv-label">EWMA 校准倍率</span>
            <span class="tw-kv-val tabular">热身 ×${lat.warmup?.scale_factor ?? "-"} (${lat.warmup?.sample_count ?? 0}) · 实战 ×${lat.practice?.scale_factor ?? "-"} (${lat.practice?.sample_count ?? 0})</span>
          </div>
        </div>
      </section>
      ${analysisHtml}
    `;
  }

  function renderSandboxTab() {
    const isSandbox = tm.targetUser === "sandbox";
    const lockedSandbox = localSandboxOnly();
    const summary = isSandbox
      ? tm.catalogData?.sandbox_summary
      : tm.catalogData?.production_summary;
    const p = summary?.profile || app.state.bootstrap?.profile || {};

    return `
      <section class="tw-card ${isSandbox ? "" : "is-warn"}">
        <div class="tw-section-head">
          <h3 class="tw-section-title">测试数据隔离策略</h3>
          <span class="tw-tag ${isSandbox ? "is-sage" : "is-gold"}">${isSandbox ? "推荐 · 零污染" : "注意 · 写入正式库"}</span>
        </div>
        <div class="tw-btn-row">
          <button id="tw-use-sandbox" class="tw-btn is-flex ${isSandbox ? "is-sage" : ""}" type="button" title="test-sandbox-user">
            🧪 测试沙盒
          </button>
          <button id="tw-use-prod" class="tw-btn is-flex ${!isSandbox ? "is-primary" : ""}" type="button" title="${lockedSandbox ? "本地免登录沙盒模式：仅测试沙盒可用" : "local-mvp-user"}" ${lockedSandbox ? "disabled" : ""}>
            👤 正式账号
          </button>
        </div>
        ${lockedSandbox ? `<p class="tw-sub" style="margin-bottom:0;">本地免登录沙盒模式：当前以 test-sandbox-user 直接进入，无法切换到正式账号。</p>` : ""}
        <div class="tw-kv-grid">
          <div class="tw-kv"><span class="tw-kv-label">能力 / 连胜 / 盾</span><span class="tw-kv-val tabular">${Number(p.ability_score ?? 1.0).toFixed(1)} · ${p.current_streak ?? 0} 天 · 盾 ${p.streak_freeze_left ?? 0}/2</span></div>
          <div class="tw-kv"><span class="tw-kv-label">能量 / 紫水晶</span><span class="tw-kv-val tabular">能量 ${p.energy ?? 5}/5 · 紫水晶 ${p.amethysts ?? 5}</span></div>
          <div class="tw-kv"><span class="tw-kv-label">三维经验 XP</span><span class="tw-kv-val tabular">敏 ${p.xp_agility ?? 0} / 构 ${p.xp_structure ?? 0} / 控 ${p.xp_composure ?? 0}</span></div>
          <div class="tw-kv"><span class="tw-kv-label">换一换 / 成就</span><span class="tw-kv-val tabular">剩余 ${summary?.reroll_remaining ?? "-"} 次 · 徽章 ${summary?.unlocked_achievements ?? 0}/${summary?.total_achievements ?? 5}</span></div>
        </div>
      </section>

      <section class="tw-card">
        <div class="tw-section-head">
          <h3 class="tw-section-title">一键注入测试场景预设（仅作用于测试沙盒）</h3>
        </div>
        <p class="tw-sub">秒级构造典型账号状态，快速验证首日引导、连胜里程碑解锁与周复盘对比卡。</p>
        <div class="tw-item-list">
          ${[
            ["fresh", "全新零记录用户", "0 打卡、0 XP、周复盘空状态、换一换可用"],
            ["completed_today", "今日已完成 1 场（能量 0/5）", "能量已耗尽 (0/5)、火焰亮起、解锁前 3 项徽章，可秒测能量不足拦截与兑换"],
            ["streak_2_ready", "连续打卡 2 天（待今天打卡）", "再跑完今天 1 轮即刻触发「三日连胜」成就弹窗"],
            ["streak_6_ready", "连续打卡 6 天（待今天打卡）", "再跑完今天 1 轮即刻触发「七日习惯养成」成就弹窗"],
            ["weekly_rich", "本周多日丰富数据（含真实 WAV 切片）", "周初到最新 3 场阶梯涨分 + 微自省，秒测周复盘全模块"],
          ]
            .map(
              ([key, title, desc]) => `
            <button class="tw-item-card" data-seed="${key}" type="button">
              <div class="tw-item-top">
                <span class="tw-item-title">${title}</span>
                <span class="tw-tag is-terra">注入</span>
              </div>
              <div class="tw-item-desc">${desc}</div>
            </button>
          `
            )
            .join("")}
        </div>
      </section>

      <section class="tw-card">
        <h3 class="tw-section-title">快捷重置与道具调试</h3>
        ${
          isSandbox
            ? `
          <div class="tw-btn-row">
            <button id="tw-tune-energy-empty" class="tw-btn is-flex" type="button">能量清零 (0/5)</button>
            <button id="tw-tune-energy-full" class="tw-btn is-flex" type="button">充满能量 (5/5)</button>
            <button id="tw-tune-amethyst-add" class="tw-btn is-flex" type="button">+5 紫水晶</button>
          </div>
          <div class="tw-btn-row">
            <button id="tw-tune-shield-zero" class="tw-btn is-flex" type="button">盾牌归零 (0/2)</button>
            <button id="tw-tune-ability-up" class="tw-btn is-flex" type="button">能力 +0.5 阶（测升阶奖励）</button>
          </div>
        `
            : ""
        }
        <div class="tw-btn-row">
          <button id="tw-reset-reroll" class="tw-btn is-flex" type="button">重置今日「换一换」次数</button>
          <button id="tw-restore-tip" class="tw-btn is-flex" type="button">恢复显示每日贴士</button>
        </div>
        ${
          isSandbox
            ? `<button id="tw-reset-all" class="tw-btn is-danger" type="button">清空测试沙盒全部数据与切片</button>`
            : `
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--spot-danger);font-weight:700;">
            <input id="tw-confirm-prod" type="checkbox" ${tm.confirmProdReset ? "checked" : ""} />
            我确认要清空正式账号（local-mvp-user）的全部本地练习记录
          </label>
          <button id="tw-reset-all" class="tw-btn is-danger" type="button" ${tm.confirmProdReset ? "" : "disabled"}>
            清空正式账号全部数据
          </button>
        `
        }
      </section>
    `;
  }

  function renderWorkbench() {
    if (!tm.enabled) return;
    let bodyHtml = "";
    if (tm.tab === "modes") bodyHtml = renderModesTab();
    else if (tm.tab === "audio") bodyHtml = renderAudioTab();
    else if (tm.tab === "inspect") bodyHtml = renderInspectTab();
    else bodyHtml = renderSandboxTab();

    $wb.innerHTML = `
      ${renderHeader()}
      <div class="tw-body">${bodyHtml}</div>
    `;

    bindWorkbenchEvents();
    updateLiveTelemetry();
  }

  function bindWorkbenchEvents() {
    const $collapse = document.getElementById("tw-collapse");
    if ($collapse) $collapse.onclick = () => setCollapsed(true);
    const $exit = document.getElementById("tw-exit");
    if ($exit) $exit.onclick = () => disableTestMode();
    const $quickEnv = document.getElementById("tw-quick-env");
    if ($quickEnv && !localSandboxOnly()) {
      $quickEnv.onclick = () => switchTargetUser(tm.targetUser === "sandbox" ? "production" : "sandbox");
    }

    $wb.querySelectorAll("[data-tw-theme]").forEach((btn) => {
      btn.onclick = () => {
        applyThemeChoice(btn.dataset.twTheme);
        renderWorkbench();
      };
    });
    $wb.querySelectorAll("[data-tw-width]").forEach((btn) => {
      btn.onclick = () => {
        applyPhoneWidth(Number(btn.dataset.twWidth));
        renderWorkbench();
      };
    });
    $wb.querySelectorAll("[data-tw-tab]").forEach((btn) => {
      btn.onclick = () => {
        tm.tab = btn.dataset.twTab;
        renderWorkbench();
      };
    });

    if (tm.tab === "modes") bindModesEvents();
    else if (tm.tab === "audio") bindAudioEvents();
    else if (tm.tab === "inspect") bindInspectEvents();
    else if (tm.tab === "sandbox") bindSandboxEvents();
  }

  function bindModesEvents() {
    const cat = tm.catalogData?.catalog;
    if (!cat) return;

    const $pickRandom = document.getElementById("tw-pick-random");
    if ($pickRandom) {
      $pickRandom.onclick = () => {
        const wCodes = cat.warmup_order;
        const pCodes = cat.practice_order;
        tm.warmupCode = wCodes[Math.floor(Math.random() * wCodes.length)];
        tm.practiceCode = pCodes[Math.floor(Math.random() * pCodes.length)];
        if (tm.warmupCode === "M01") {
          const all = cat.warmups.M01.items.map((c) => c.id);
          all.sort(() => Math.random() - 0.5);
          tm.m01SelectedIds = all.slice(0, 10);
        } else if (tm.warmupCode === "M24") {
          const items = cat.warmups.M24.items;
          tm.m24ItemId = items[Math.floor(Math.random() * items.length)].id;
        } else {
          const items = cat.warmups.M02.items;
          tm.m02UseCustom = false;
          tm.m02ItemId = items[Math.floor(Math.random() * items.length)].id;
        }
        const pItems = cat.practices[tm.practiceCode].items;
        tm.practiceItemIds[tm.practiceCode] = pItems[Math.floor(Math.random() * pItems.length)].id;
        renderWorkbench();
      };
    }

    const $launchHome = document.getElementById("tw-launch-home");
    if ($launchHome) {
      $launchHome.onclick = async () => {
        try {
          await buildSelectedCombo(true);
          app.state.warmupResult = null;
          await app.switchTab("home");
          app.showToast("已应用到今日首页，点击「开始今日 3 分钟」即可完整串行测试");
          renderWorkbench();
        } catch (e) {
          app.showToast(`应用失败：${e.message}`);
        }
      };
    }

    const $launchW = document.getElementById("tw-launch-warmup");
    if ($launchW) {
      $launchW.onclick = async () => {
        try {
          await buildSelectedCombo(false);
          app.state.warmupResult = null;
          app.openFlowView("warmup");
          renderWorkbench();
        } catch (e) {
          app.showToast(`打开热身失败：${e.message}`);
        }
      };
    }

    const $launchP = document.getElementById("tw-launch-practice");
    if ($launchP) {
      $launchP.onclick = async () => {
        try {
          await buildSelectedCombo(false);
          app.openFlowView("practice");
          renderWorkbench();
        } catch (e) {
          app.showToast(`打开实战失败：${e.message}`);
        }
      };
    }

    $wb.querySelectorAll("[data-wcode]").forEach((btn) => {
      btn.onclick = () => {
        tm.warmupCode = btn.dataset.wcode;
        renderWorkbench();
      };
    });
    $wb.querySelectorAll("[data-pcode]").forEach((btn) => {
      btn.onclick = () => {
        tm.practiceCode = btn.dataset.pcode;
        renderWorkbench();
      };
    });

    // M01 controls
    const $m01All = document.getElementById("tw-m01-all");
    if ($m01All) {
      $m01All.onclick = () => {
        tm.m01SelectedIds = cat.warmups.M01.items.map((c) => c.id);
        renderWorkbench();
      };
    }
    const $m01Def = document.getElementById("tw-m01-def");
    if ($m01Def) {
      $m01Def.onclick = () => {
        tm.m01SelectedIds = cat.warmups.M01.items.slice(0, 10).map((c) => c.id);
        tm.m01IntervalMs = 2500;
        renderWorkbench();
      };
    }
    const $m01Shuf = document.getElementById("tw-m01-shuffle");
    if ($m01Shuf) {
      $m01Shuf.onclick = () => {
        const copy = tm.m01SelectedIds.slice();
        copy.sort(() => Math.random() - 0.5);
        tm.m01SelectedIds = copy;
        renderWorkbench();
      };
    }
    $wb.querySelectorAll("[data-m01-iv]").forEach((btn) => {
      btn.onclick = () => {
        tm.m01IntervalMs = Number(btn.dataset.m01Iv);
        renderWorkbench();
      };
    });
    $wb.querySelectorAll("[data-m01-first]").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const cid = btn.dataset.m01First;
        tm.m01SelectedIds = [cid, ...tm.m01SelectedIds.filter((x) => x !== cid)];
        renderWorkbench();
      };
    });
    $wb.querySelectorAll("[data-m01-toggle]").forEach((card) => {
      card.onclick = () => {
        const cid = card.dataset.m01Toggle;
        if (tm.m01SelectedIds.includes(cid)) {
          if (tm.m01SelectedIds.length <= 1) {
            app.showToast("至少保留 1 张闪卡");
            return;
          }
          tm.m01SelectedIds = tm.m01SelectedIds.filter((x) => x !== cid);
        } else {
          tm.m01SelectedIds = [...tm.m01SelectedIds, cid];
        }
        renderWorkbench();
      };
    });

    // M24 controls
    $wb.querySelectorAll("[data-m24-pick]").forEach((btn) => {
      btn.onclick = () => {
        tm.m24ItemId = btn.dataset.m24Pick;
        renderWorkbench();
      };
    });

    // M02 controls
    $wb.querySelectorAll("[data-m02-pick]").forEach((btn) => {
      btn.onclick = () => {
        tm.m02UseCustom = false;
        tm.m02ItemId = btn.dataset.m02Pick;
        renderWorkbench();
      };
    });
    const $m02Chk = document.getElementById("tw-m02-custom-chk");
    if ($m02Chk) {
      $m02Chk.onchange = () => {
        tm.m02UseCustom = $m02Chk.checked;
        renderWorkbench();
      };
    }
    const $m02En = document.getElementById("tw-m02-fill-en");
    if ($m02En) {
      $m02En.onclick = () => {
        tm.m02UseCustom = true;
        tm.m02CustomTitle = "English Tongue Twister";
        tm.m02CustomText = "Peter Piper picked a peck of pickled peppers.";
        tm.m02TargetReps = 2;
        renderWorkbench();
      };
    }
    const $m02Title = document.getElementById("tw-m02-custom-title");
    if ($m02Title) $m02Title.oninput = () => (tm.m02CustomTitle = $m02Title.value);
    const $m02Text = document.getElementById("tw-m02-custom-text");
    if ($m02Text) $m02Text.oninput = () => (tm.m02CustomText = $m02Text.value);
    const $m02Reps = document.getElementById("tw-m02-target-reps");
    if ($m02Reps) $m02Reps.oninput = () => (tm.m02TargetReps = Math.max(1, Math.min(6, Number($m02Reps.value) || 3)));

    // Practice item selection
    $wb.querySelectorAll("[data-pitem]").forEach((btn) => {
      btn.onclick = () => {
        tm.practiceItemIds[tm.practiceCode] = btn.dataset.pitem;
        renderWorkbench();
      };
    });

    // Practice overrides
    const $m06Kw = document.getElementById("tw-m06-kw");
    if ($m06Kw) $m06Kw.oninput = () => (tm.m06CustomKeyword = $m06Kw.value);

    const $m10Word = document.getElementById("tw-m10-word");
    if ($m10Word) $m10Word.oninput = () => (tm.m10InjectWord = $m10Word.value);
    const $m10Sec = document.getElementById("tw-m10-sec");
    if ($m10Sec) $m10Sec.oninput = () => (tm.m10InjectAtSec = $m10Sec.value);
    $wb.querySelectorAll("[data-m10-sec]").forEach((btn) => {
      btn.onclick = () => {
        tm.m10InjectAtSec = btn.dataset.m10Sec;
        renderWorkbench();
      };
    });
    $wb.querySelectorAll("[data-m10-word]").forEach((btn) => {
      btn.onclick = () => {
        tm.m10InjectWord = btn.dataset.m10Word;
        renderWorkbench();
      };
    });

    const $m19Speaker = document.getElementById("tw-m19-speaker");
    if ($m19Speaker) $m19Speaker.oninput = () => (tm.m19Speaker = $m19Speaker.value);
    const $m19Sec = document.getElementById("tw-m19-sec");
    if ($m19Sec) $m19Sec.oninput = () => (tm.m19InterruptAtSec = $m19Sec.value);
    const $m19Text = document.getElementById("tw-m19-text");
    if ($m19Text) $m19Text.oninput = () => (tm.m19Text = $m19Text.value);
    $wb.querySelectorAll("[data-m19-sec]").forEach((btn) => {
      btn.onclick = () => {
        tm.m19InterruptAtSec = btn.dataset.m19Sec;
        renderWorkbench();
      };
    });

    // Tip picker
    $wb.querySelectorAll("[data-tip-pick]").forEach((btn) => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.tipPick);
        tm.tipIndex = tm.tipIndex === idx ? null : idx;
        renderWorkbench();
      };
    });
  }

  function bindAudioEvents() {
    $wb.querySelectorAll("[data-script]").forEach((btn) => {
      btn.onclick = () => applyScriptPreset(btn.dataset.script);
    });

    const $txt = document.getElementById("tw-tts-text");
    if ($txt) $txt.oninput = () => (tm.ttsText = $txt.value);
    const $lang = document.getElementById("tw-tts-lang");
    if ($lang) $lang.onchange = () => (tm.ttsLang = $lang.value);
    const $mode = document.getElementById("tw-tts-mode");
    if ($mode) $mode.onchange = () => (tm.ttsMode = $mode.value);
    const $pause = document.getElementById("tw-tts-pause");
    if ($pause) $pause.oninput = () => (tm.ttsPauseMs = Number($pause.value) || 0);

    const runSynth = async (stage) => {
      tm.ttsBusy = true;
      renderWorkbench();
      try {
        const { blob, durationSec, engine } = await synthesizeWavFromBackend();
        tm.ttsBusy = false;
        renderWorkbench();
        if (!stage) {
          app.showToast(`语音已合成 (${durationSec}s · ${engine})`);
          return;
        }
        await injectAudioIntoPipeline(stage, blob, `test_${stage}.wav`, durationSec);
      } catch (e) {
        tm.ttsBusy = false;
        renderWorkbench();
        app.showToast(`合成或提交失败：${e.message}`, 4000);
      }
    };

    const $prev = document.getElementById("tw-tts-preview-btn");
    if ($prev) $prev.onclick = () => runSynth(null);
    const $runW = document.getElementById("tw-tts-run-warmup");
    if ($runW) $runW.onclick = () => runSynth("warmup");
    const $runP = document.getElementById("tw-tts-run-practice");
    if ($runP) $runP.onclick = () => runSynth("practice");

    // Local file upload
    const $file = document.getElementById("tw-upload-file");
    if ($file) {
      $file.onchange = () => {
        tm.uploadFile = $file.files && $file.files[0] ? $file.files[0] : null;
      };
    }

    const runUpload = async (stage) => {
      if (!tm.uploadFile) {
        app.showToast("请先选择一个本地音频文件");
        return;
      }
      tm.uploadBusy = true;
      renderWorkbench();
      try {
        const { blob, durationSec } = await convertLocalFileToWav16k(tm.uploadFile);
        tm.uploadBusy = false;
        renderWorkbench();
        await injectAudioIntoPipeline(stage, blob, `upload_${stage}.wav`, durationSec);
      } catch (e) {
        tm.uploadBusy = false;
        renderWorkbench();
        app.showToast(`上传分析失败：${e.message}`, 4000);
      }
    };

    const $upW = document.getElementById("tw-upload-warmup");
    if ($upW) $upW.onclick = () => runUpload("warmup");
    const $upP = document.getElementById("tw-upload-practice");
    if ($upP) $upP.onclick = () => runUpload("practice");

    // Zero-API UI Previews
    $wb.querySelectorAll("[data-preview]").forEach((btn) => {
      btn.onclick = async () => {
        const kind = btn.dataset.preview;
        try {
          if (kind === "clear") {
            app.closeRewardModal();
            if (app.closePurchaseSheet) app.closePurchaseSheet();
            app.setAnalyzing(false);
            app.state.micError = null;
            app.render();
            return;
          }
          if (kind === "analyzing") {
            app.setAnalyzing(true, "正在为你整理表达反馈…", ["捕捉语速与停顿节奏…", "梳理表达结构与亮点…", "剪出高光与优化片段…"], 3);
            setTimeout(() => app.setAnalyzing(false), 3200);
            return;
          }
          if (kind === "mic_error") {
            app.state.micError = {
              title: "麦克风权限未开启",
              description: "（测试预览）浏览器拒绝了麦克风访问。请点击地址栏左侧的权限图标，将「麦克风」设为允许，再点击下方重试。",
              systemHint: "若没有权限弹窗，请检查系统「设置 → 隐私与安全性 → 麦克风」，开启浏览器访问权限。",
            };
            if (app.state.view !== "warmup" && app.state.view !== "practice") {
              await buildSelectedCombo(false);
              app.openFlowView("practice");
            } else {
              app.render();
            }
            return;
          }
          if (kind === "xp_modal") {
            const p = app.state.bootstrap?.profile;
            app.showLoopXpModal(
              { profile: p },
              { agility: 18, structure: 24, composure: 16 },
              []
            );
            return;
          }
          if (kind === "ach_modal") {
            const allAch = app.state.bootstrap?.achievements || [];
            app.showAchievementModal(
              allAch.slice(0, 2).length
                ? allAch.slice(0, 2)
                : [{ key: "first_loop", title: "初次开口", desc: "完成首次 3 分钟即兴表达闭环", icon: "sparkles" }],
              () => app.closeRewardModal()
            );
            return;
          }

          const combo = await buildSelectedCombo(false);
          const mockRes = await app.apiPostJson("/api/test/mock-preview", {
            kind,
            warmup_payload: combo.warmup,
            practice_payload: combo.practice,
          });
          if (kind === "warmup_reward") {
            app.state.warmupResult = mockRes;
            app.openFlowView("warmup");
            app.showWarmupRewardModal(mockRes);
            tm.lastAnalysis = { stage: "warmup", estimatedSec: 0, data: mockRes };
          } else {
            app.state.feedbackData = mockRes;
            app.openFlowView("feedback");
            tm.lastAnalysis = { stage: "practice", estimatedSec: 0, data: mockRes };
          }
          renderWorkbench();
        } catch (e) {
          app.showToast(`预览失败：${e.message}`);
        }
      };
    });
  }

  function bindInspectEvents() {
    const $ref = document.getElementById("tw-refresh-diag");
    if ($ref) {
      $ref.onclick = async () => {
        await loadCatalog();
        renderWorkbench();
        app.showToast("诊断信息已刷新");
      };
    }
    const $copy = document.getElementById("tw-copy-json");
    if ($copy && tm.lastAnalysis) {
      $copy.onclick = async () => {
        try {
          await navigator.clipboard.writeText(JSON.stringify(tm.lastAnalysis.data, null, 2));
          app.showToast("已复制完整响应 JSON");
        } catch {
          app.showToast("浏览器未允许剪贴板访问");
        }
      };
    }
  }

  function bindSandboxEvents() {
    const $useSb = document.getElementById("tw-use-sandbox");
    if ($useSb) $useSb.onclick = () => switchTargetUser("sandbox");
    const $useProd = document.getElementById("tw-use-prod");
    if ($useProd) $useProd.onclick = () => switchTargetUser("production");

    $wb.querySelectorAll("[data-seed]").forEach((btn) => {
      btn.onclick = async () => {
        const preset = btn.dataset.seed;
        try {
          if (tm.targetUser !== "sandbox") {
            await switchTargetUser("sandbox");
          }
          await app.apiPostJson("/api/test/seed", { preset });
          app.closeRewardModal();
          if (app.closePurchaseSheet) app.closePurchaseSheet();
          app.state.warmupResult = null;
          app.state.feedbackData = null;
          await app.loadBootstrap(true);
          await loadCatalog();
          if (preset === "weekly_rich") {
            await app.switchTab("weekly");
          } else {
            await app.switchTab("home");
          }
          app.showToast(`已注入沙盒场景：${preset}`);
          renderWorkbench();
        } catch (e) {
          app.showToast(`场景注入失败：${e.message}`);
        }
      };
    });

    const bindTune = (id, payload, msgFn) => {
      const btn = document.getElementById(id);
      if (!btn) return;
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          if (tm.targetUser !== "sandbox") {
            await switchTargetUser("sandbox");
          }
          const res = await app.apiPostJson("/api/test/profile-tune", payload);
          if (app.state.bootstrap && res.profile) {
            app.state.bootstrap.profile = res.profile;
            if (res.shop_items) app.state.bootstrap.shop_items = res.shop_items;
          }
          if (tm.catalogData && res.summary) {
            tm.catalogData.sandbox_summary = res.summary;
          } else {
            await loadCatalog();
          }
          if (app.closePurchaseSheet) app.closePurchaseSheet();
          if (app.renderTopStatusBar) app.renderTopStatusBar();
          app.render();
          renderWorkbench();
          const toastText = typeof msgFn === "function" ? msgFn(res) : msgFn;
          app.showToast(toastText, 3000);
        } catch (e) {
          btn.disabled = false;
          if (e.status === 404) {
            app.showToast("后端服务未加载最新接口（404），请重启本地 uvicorn 服务（建议加 --reload）", 4500);
          } else {
            app.showToast(`调试失败：${e.message}`, 3500);
          }
        }
      };
    };
    bindTune("tw-tune-energy-empty", { energy: 0 }, "沙盒能量已设为 0/5");
    bindTune("tw-tune-energy-full", { energy: 5 }, "沙盒能量已充满 5/5");
    bindTune(
      "tw-tune-amethyst-add",
      { amethysts_delta: 5 },
      (res) => `沙盒已增加 +5 紫水晶（当前 ${res.profile?.amethysts ?? "-"} 枚）`
    );
    bindTune("tw-tune-shield-zero", { streak_freeze_left: 0 }, "沙盒免断签盾牌已设为 0/2");
    bindTune("tw-tune-ability-up", { xp_delta: 50 }, (res) => {
      const score = Number(res.profile?.ability_score ?? 1.0).toFixed(1);
      const bonus = res.amethyst_reward?.amethyst_gained || 0;
      return bonus > 0
        ? `沙盒能力值升至 ${score} · 触发整数进阶奖励 +${bonus} 紫水晶！`
        : `沙盒能力值已提升至 ${score}`;
    });

    const $resetReroll = document.getElementById("tw-reset-reroll");
    if ($resetReroll) {
      $resetReroll.onclick = async () => {
        try {
          await app.apiPostJson("/api/test/reset", {
            scope: "reroll_only",
            target_user: tm.targetUser,
          });
          await app.loadBootstrap(true);
          await loadCatalog();
          app.render();
          renderWorkbench();
          app.showToast("已重置今日「换一换」次数");
        } catch (e) {
          app.showToast(`重置失败：${e.message}`);
        }
      };
    }

    const $restoreTip = document.getElementById("tw-restore-tip");
    if ($restoreTip) {
      $restoreTip.onclick = () => {
        app.setTipHidden(false);
        app.render();
        app.showToast("已恢复显示每日贴士");
      };
    }

    const $chk = document.getElementById("tw-confirm-prod");
    if ($chk) {
      $chk.onchange = () => {
        tm.confirmProdReset = $chk.checked;
        renderWorkbench();
      };
    }

    const $resetAll = document.getElementById("tw-reset-all");
    if ($resetAll) {
      $resetAll.onclick = async () => {
        try {
          await app.apiPostJson("/api/test/reset", {
            scope: "all",
            target_user: tm.targetUser,
            confirm_production: tm.targetUser === "production" ? tm.confirmProdReset : false,
          });
          tm.confirmProdReset = false;
          app.closeRewardModal();
          if (app.closePurchaseSheet) app.closePurchaseSheet();
          app.state.warmupResult = null;
          app.state.feedbackData = null;
          await app.loadBootstrap(true);
          await loadCatalog();
          await app.switchTab("home");
          renderWorkbench();
          app.showToast("数据已清空并归零");
        } catch (e) {
          app.showToast(`清空失败：${e.message}`);
        }
      };
    }
  }

  /* ========================================================================
     EVENT SUBSCRIPTIONS & GLOBAL ACTIVATION SHORTCUTS
     ======================================================================== */

  document.addEventListener("click", (e) => {
    const fabEl = e.target && e.target.closest ? e.target.closest("#test-drawer-fab") : null;
    if (fabEl) {
      if (!tm.enabled) enableTestMode({ updateUrl: true });
      else setCollapsed(false);
    }
  });

  app.onEvent((name, detail) => {
    if (name === "ready") {
      const serverDefault = Boolean(detail.bootstrap?.test_mode?.default_enabled);
      const allowed = detail.bootstrap?.test_mode?.allowed !== false;
      if (allowed && (hasTestQueryFlag() || serverDefault)) {
        enableTestMode({ updateUrl: hasTestQueryFlag() });
      }
    }
    if (!tm.enabled) return;

    if (name === "warmup:analyzed") {
      tm.lastAnalysis = {
        stage: "warmup",
        estimatedSec: detail.estimatedSec,
        data: detail.result,
      };
      loadCatalog().then(() => renderWorkbench()).catch(() => {});
      return;
    }
    if (name === "practice:analyzed") {
      tm.lastAnalysis = {
        stage: "practice",
        estimatedSec: detail.estimatedSec,
        data: detail.result,
      };
      loadCatalog().then(() => renderWorkbench()).catch(() => {});
      return;
    }
    if (name === "theme:changed") {
      tm.themeChoice = detail.pref === "system" ? "auto" : detail.pref;
      renderWorkbench();
      return;
    }
    if (name === "reflect:saved" || name === "bootstrap" || name === "settings:updated") {
      loadCatalog().then(() => {
        if (tm.tab === "sandbox" || tm.tab === "inspect") renderWorkbench();
        else updateLiveTelemetry();
      }).catch(() => {});
      return;
    }
    if (
      name === "render" ||
      name === "recording:start" ||
      name === "recording:tick" ||
      name === "recording:stop" ||
      name === "event:m10" ||
      name === "event:m19" ||
      name === "shop:purchased" ||
      name === "practice:started" ||
      name === "warmup:analyzed" ||
      name === "practice:analyzed" ||
      name === "reflect:saved"
    ) {
      updateLiveTelemetry();
      if (
        (name === "shop:purchased" ||
          name === "practice:started" ||
          name === "warmup:analyzed" ||
          name === "practice:analyzed" ||
          name === "reflect:saved") &&
        tm.tab === "sandbox"
      ) {
        loadCatalog().then(() => renderWorkbench()).catch(() => {});
      }
    }
  });

  // Keyboard shortcut: Ctrl + Shift + T toggles Test Mode anytime
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.shiftKey && (e.key === "T" || e.key === "t")) {
      e.preventDefault();
      if (tm.enabled) disableTestMode();
      else enableTestMode({ updateUrl: true });
    }
  });

  // Discreet 5-tap gesture on the brand title (within 2s) to enter Test Mode on mobile/touch
  let tapCount = 0;
  let tapResetId = null;
  document.addEventListener("click", (e) => {
    const titleEl = e.target && e.target.closest ? e.target.closest(".brand-title") : null;
    if (!titleEl) return;
    tapCount += 1;
    clearTimeout(tapResetId);
    tapResetId = setTimeout(() => (tapCount = 0), 1800);
    if (tapCount >= 5) {
      tapCount = 0;
      if (!tm.enabled) enableTestMode({ updateUrl: true });
      else setCollapsed(false);
    }
  });

  // If app already fired ready before this script loaded
  if (app.state.bootstrap && (hasTestQueryFlag() || app.state.bootstrap?.test_mode?.default_enabled)) {
    enableTestMode({ updateUrl: hasTestQueryFlag() });
  }
})();
