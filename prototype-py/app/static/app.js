/* ==========================================================================
   即席 iTALK — Mobile-First MVP Frontend Logic
   Full 3-min loop: Home -> 30s Warm-up -> Micro-Reward -> 90s Practice ->
   60s AI Slice Feedback + 20s Micro-Reflection -> Weekly Growth Report
   ========================================================================== */

const state = {
  tab: "home",          // home | studio | weekly
  view: "home",         // home | studio | weekly | warmup | practice | feedback
  bootstrap: null,
  weekly: null,
  activeCombo: null,    // { warmup, practice }
  warmupResult: null,
  feedbackData: null,

  // Recording runtime
  recorder: null,
  stream: null,
  audioCtx: null,
  analyser: null,
  rafId: null,
  chunks: [],
  recording: false,
  pausedForInterrupt: false,
  recStartMs: 0,
  elapsedSec: 0,
  timerId: null,
  flashTimerId: null,
  prepTimerId: null,
  prepRemaining: 0,
  cardIndex: 0,
  cardTimestampsMs: [],
  twistTriggered: false,
  twistEventMs: null,
  interruptTriggered: false,
  interruptEndMs: null,
  fileUploadContext: null, // "warmup" | "practice"
  selectedGood: "",
  selectedFocus: "",
  reflectionSaved: false,
  micError: null,
};

const $root = document.getElementById("screen-root");
const $nav = document.getElementById("bottom-nav");
const $overlay = document.getElementById("analyzing-overlay");
const $overlayTitle = document.getElementById("analyzing-title");
const $overlayStep = document.getElementById("analyzing-step");
const $toast = document.getElementById("toast");
const $fileInput = document.getElementById("audio-file-input");

function showToast(msg, ms = 2600) {
  $toast.textContent = msg;
  $toast.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => $toast.classList.add("hidden"), ms);
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatMMSS(sec) {
  const s = Math.max(0, Math.floor(sec));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function highlightFillers(text) {
  const escaped = escapeHtml(text);
  return escaped.replace(
    /(那个|然后|就是说?|其实|怎么说呢?|嗯+|呃+|\bum+\b|\buh+\b|\ber+\b|\blike\b|\byou\s+know\b|\bi\s+mean\b|\bkind\s+of\b|\bsort\s+of\b|\bactually\b|\bbasically\b)/gi,
    '<span class="filler-hl">$1</span>'
  );
}

async function apiGet(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error((await res.text()) || `HTTP ${res.status}`);
  return res.json();
}

async function apiPostJson(url, data) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) throw new Error((await res.text()) || `HTTP ${res.status}`);
  return res.json();
}

async function apiPostForm(url, formData) {
  const res = await fetch(url, { method: "POST", body: formData });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const j = await res.json();
      if (j.detail) detail = j.detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

/* ==========================================================================
   AUDIO RECORDING & LIVE WAVEFORM ENGINE
   ========================================================================== */

function pickSupportedMime() {
  if (typeof MediaRecorder === "undefined") return "";
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4;codecs=mp4a.40.2",
    "audio/mp4",
    "audio/ogg;codecs=opus",
  ];
  for (const m of candidates) {
    if (MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}

async function startMicCapture(onVolume) {
  let stream;
  let ctx;
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(window.isSecureContext
        ? "当前浏览器不支持麦克风录制，可使用下方「上传本地音频测试」。"
        : "请使用 localhost、127.0.0.1 或 HTTPS 打开页面，浏览器才允许访问麦克风。");
    }
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const mime = pickSupportedMime();
    const recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    state.chunks = [];
    recorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) state.chunks.push(e.data);
    };

    // Live volume analyser for waveform & mic orb pulse
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) throw new Error("当前浏览器不支持实时音频分析，可使用下方「上传本地音频测试」。");
    ctx = new AudioCtx();
    if (ctx.state === "suspended") await ctx.resume();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 64;
    src.connect(analyser);

    state.stream = stream;
    state.recorder = recorder;
    state.audioCtx = ctx;
    state.analyser = analyser;
    state.recording = true;
    state.recStartMs = Date.now();
    state.micError = null;
    recorder.start(250);

    const freqData = new Uint8Array(analyser.frequencyBinCount);
    const loop = () => {
      if (!state.recording) return;
      analyser.getByteFrequencyData(freqData);
      let sum = 0;
      for (let i = 0; i < freqData.length; i++) sum += freqData[i];
      const avg = sum / freqData.length / 255;
      onVolume(avg, freqData);
      state.rafId = requestAnimationFrame(loop);
    };
    loop();
  } catch (error) {
    if (stream) stream.getTracks().forEach((track) => track.stop());
    if (ctx) await ctx.close().catch(() => {});
    state.micError = getMicErrorGuidance(error);
    throw new Error(state.micError.title);
  }
}

function getMicErrorGuidance(error) {
  const name = error?.name || "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
    return {
      title: "麦克风权限未开启",
      description: "浏览器拒绝了麦克风访问。请点击地址栏左侧的锁形/权限图标，将「麦克风」设为允许，再点击下方重试。",
      systemHint: "若没有权限弹窗，请检查 Windows「设置 → 隐私和安全性 → 麦克风」，开启「麦克风访问权限」和「让桌面应用访问麦克风」。",
    };
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return {
      title: "没有检测到麦克风",
      description: "请连接耳机或麦克风，确认系统已识别输入设备后重试。",
      systemHint: "也可以不上传麦克风录音，直接使用下方「上传本地音频测试」。",
    };
  }
  if (name === "NotReadableError" || name === "AbortError") {
    return {
      title: "麦克风暂时不可用",
      description: "麦克风可能被其他会议或录音软件占用，请关闭它们后重试。",
      systemHint: "也可以检查 Windows 麦克风隐私权限是否允许桌面应用访问。",
    };
  }
  return {
    title: "无法启动麦克风",
    description: error?.message || "浏览器未能启动录音，请更换浏览器或检查麦克风设置。",
    systemHint: "推荐使用 Firefox、Chrome 或 Edge，也可使用下方「上传本地音频测试」。",
  };
}

function renderMicPermissionCard() {
  if (!state.micError) return "";
  return `
    <section class="mic-permission-card" role="alert">
      <strong>${escapeHtml(state.micError.title)}</strong>
      <p>${escapeHtml(state.micError.description)}</p>
      <p class="mic-permission-system">${escapeHtml(state.micError.systemHint)}</p>
      <div class="mic-permission-actions">
        <button id="btn-mic-retry" class="btn-primary" type="button">重试麦克风</button>
        <a class="btn-ghost" href="${escapeHtml(window.location.href)}" target="_blank" rel="noopener">在浏览器中打开</a>
      </div>
      <span class="muted">授权后会再次请求权限；也可上传已有音频继续练习。</span>
    </section>
  `;
}

function stopMicCapture() {
  return new Promise((resolve) => {
    clearInterval(state.timerId);
    clearInterval(state.flashTimerId);
    clearInterval(state.prepTimerId);
    cancelAnimationFrame(state.rafId);
    state.recording = false;

    const cleanup = () => {
      if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
      if (state.audioCtx) state.audioCtx.close().catch(() => {});
      state.stream = null;
      state.audioCtx = null;
      state.analyser = null;
      state.recorder = null;
    };

    if (!state.recorder || state.recorder.state === "inactive") {
      cleanup();
      resolve(null);
      return;
    }

    const mime = state.recorder.mimeType || "audio/webm";
    state.recorder.onstop = () => {
      const blob = new Blob(state.chunks, { type: mime });
      cleanup();
      resolve(blob);
    };
    state.recorder.stop();
  });
}

function abortActiveTimers() {
  clearInterval(state.timerId);
  clearInterval(state.flashTimerId);
  clearInterval(state.prepTimerId);
  cancelAnimationFrame(state.rafId);
  if (state.recording) {
    stopMicCapture();
  }
  if (window.speechSynthesis) {
    window.speechSynthesis.cancel();
  }
}

function setAnalyzing(show, title = "", steps = []) {
  if (!show) {
    $overlay.classList.add("hidden");
    clearInterval(setAnalyzing._t);
    return;
  }
  $overlayTitle.textContent = title || "正在进行声文双维分析…";
  let idx = 0;
  $overlayStep.textContent = steps[0] || "处理音频中…";
  $overlay.classList.remove("hidden");
  clearInterval(setAnalyzing._t);
  if (steps.length > 1) {
    setAnalyzing._t = setInterval(() => {
      idx = Math.min(steps.length - 1, idx + 1);
      $overlayStep.textContent = steps[idx];
    }, 2400);
  }
}

/* ==========================================================================
   NAVIGATION & BOOTSTRAP
   ========================================================================== */

async function loadBootstrap() {
  state.bootstrap = await apiGet("/api/bootstrap");
  if (!state.activeCombo) {
    state.activeCombo = {
      warmup: state.bootstrap.daily_combo.warmup,
      practice: state.bootstrap.daily_combo.practice,
    };
  }
}

async function switchTab(tab) {
  abortActiveTimers();
  state.tab = tab;
  state.view = tab;
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  $nav.classList.remove("hidden");
  $root.classList.remove("no-nav");

  if (tab === "weekly") {
    $root.innerHTML = `<div class="card" style="text-align:center;padding:36px 20px;"><div class="spinner" style="margin:0 auto 12px;"></div><div class="muted">加载本周成长对比卡…</div></div>`;
    try {
      state.weekly = await apiGet("/api/weekly-report");
    } catch (e) {
      showToast(`加载周报失败：${e.message}`);
    }
  }
  render();
}

function openFlowView(view) {
  abortActiveTimers();
  state.view = view;
  $nav.classList.add("hidden");
  $root.classList.add("no-nav");
  render();
}

/* ==========================================================================
   RENDER DISPATCHER
   ========================================================================== */

function render() {
  switch (state.view) {
    case "home":
      renderHome();
      break;
    case "studio":
      renderStudio();
      break;
    case "weekly":
      renderWeekly();
      break;
    case "warmup":
      renderWarmup();
      break;
    case "practice":
      renderPractice();
      break;
    case "feedback":
      renderFeedback();
      break;
  }
  $root.scrollTop = 0;
}

function handleRecordingError(error) {
  if (state.micError) {
    render();
    const card = $root.querySelector(".mic-permission-card");
    if (card) card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } else {
    showToast(error?.message || "录音启动失败，请重试。", 5000);
  }
}

/* ==========================================================================
   01 · HOME VIEW (今日 3 分钟)
   ========================================================================== */

function renderHome() {
  const b = state.bootstrap;
  if (!b) return;
  const p = b.profile;
  const combo = b.daily_combo;
  const doneToday = p.completed_today;
  const ringDash = doneToday ? 220 : 148;
  const lv = p.levels;

  $root.innerHTML = `
    <header class="top-bar">
      <div>
        <h1 class="brand-title">即席 iTALK</h1>
        <p class="brand-sub">每天 3 分钟 · 开口即兴健身房</p>
      </div>
      <div class="pill-row">
        <span class="pill pill-amber tabular">🔥 ${p.current_streak}天连胜</span>
        <span class="pill pill-sand">🛡 免断签×${p.streak_freeze_left}</span>
      </div>
    </header>

    <section class="card">
      <div class="hero-top">
        <div class="ring-box" aria-label="今日3分钟能量环">
          <svg viewBox="0 0 86 86">
            <circle cx="43" cy="43" r="35" fill="none" stroke="#F3EDE3" stroke-width="8"></circle>
            <circle cx="43" cy="43" r="35" fill="none" stroke="${doneToday ? "#1D8A66" : "#E85D3F"}"
              stroke-width="8" stroke-linecap="round"
              stroke-dasharray="${ringDash} 220"></circle>
          </svg>
          <div class="ring-label tabular">
            ${doneToday ? "✓" : "3 min"}
            <small>${doneToday ? "已点亮" : "今日闭环"}</small>
          </div>
        </div>
        <div>
          <span class="pill ${doneToday ? "pill-emerald" : "pill-coral"}" style="margin-bottom:6px;">
            ${doneToday ? "今日已打卡 · 可再练一轮" : "今日限时主题组合"}
          </span>
          <h2 style="margin:0 0 4px;font-size:18px;font-weight:800;">3 分钟开口闭环</h2>
          <p class="muted" style="margin:0;">不背稿 · 练结构 · 听2段精准切片</p>
        </div>
      </div>

      <div class="combo-grid">
        <div class="combo-step" style="background:var(--status-amber-soft);">
          <strong style="color:var(--status-amber);">30s 破冰</strong>
          <span>${escapeHtml(combo.warmup.name)} ${combo.warmup.code}</span>
        </div>
        <div class="combo-step" style="background:var(--accent-coral-soft);">
          <strong style="color:var(--accent-coral);">90s 实战</strong>
          <span>${escapeHtml(combo.practice.name)} ${combo.practice.code}</span>
        </div>
        <div class="combo-step" style="background:var(--status-emerald-soft);">
          <strong style="color:var(--status-emerald);">60s 反馈</strong>
          <span>2切片 + 微自省</span>
        </div>
      </div>

      <button id="btn-start-daily" class="btn-primary" type="button">
        ${doneToday ? "再来一轮今日 3 分钟" : "一键开始今日 3 分钟"}
      </button>
    </section>

    <section class="card">
      <div class="top-bar">
        <h3 class="section-title">三维表达能力</h3>
        <span class="muted">每次练习实时微涨 XP</span>
      </div>
      <div class="ability-list">
        ${renderAbilityRow("临场敏捷度", lv.agility, "var(--status-amber)")}
        ${renderAbilityRow("逻辑结构力", lv.structure, "var(--status-cobalt)")}
        ${renderAbilityRow("控场稳健度", lv.composure, "var(--status-emerald)")}
      </div>
    </section>

    <section class="card-sand" style="display:flex;align-items:flex-start;gap:10px;">
      <span class="pill" style="background:#fff;color:var(--text-secondary);flex-shrink:0;">科学贴士</span>
      <span class="secondary" style="font-size:12.5px;">${escapeHtml(combo.tip)}</span>
    </section>

    <section class="card" style="padding:13px 16px;">
      <div class="top-bar">
        <span class="muted" style="font-weight:600;">AI 引擎状态（对齐 .env）</span>
        <span class="pill pill-emerald" style="font-size:11px;">● 本地原型在线</span>
      </div>
      <div class="muted" style="margin-top:6px;line-height:1.55;">
        语音转写：<strong>${escapeHtml(b.models.asr.active_engine)}</strong><br/>
        结构评估：<strong>${escapeHtml(b.models.text.model)}</strong> · 语气诊断：<strong>${escapeHtml(b.models.omni.model)}</strong>
      </div>
    </section>
  `;

  document.getElementById("btn-start-daily").onclick = () => {
    state.activeCombo = { warmup: combo.warmup, practice: combo.practice };
    state.warmupResult = null;
    openFlowView("warmup");
  };
}

function renderAbilityRow(name, obj, color) {
  const pct = Math.max(8, Math.round(obj.progress * 100));
  return `
    <div class="ability-row">
      <div class="ability-head">
        <span style="font-weight:600;">${name}</span>
        <span class="tabular muted" style="font-weight:700;color:var(--text-secondary);">Lv.${obj.level} · ${obj.xp} XP</span>
      </div>
      <div class="bar-track">
        <div class="bar-fill" style="width:${pct}%;background:${color};"></div>
      </div>
    </div>
  `;
}

/* ==========================================================================
   STUDIO VIEW (练功房 · 自由挑练 3 破冰 + 5 实战)
   ========================================================================== */

function renderStudio() {
  const studio = state.bootstrap.studio;
  $root.innerHTML = `
    <header>
      <h1 class="page-title">自由练功房</h1>
      <p class="brand-sub">MVP 全部 3 项 30s 破冰 + 5 项 90s 即兴实战直达验证</p>
    </header>

    <div>
      <div class="top-bar" style="margin-bottom:8px;">
        <h3 class="section-title">模块一 · 30 秒破冰热身</h3>
        <span class="pill pill-amber">3 项可选</span>
      </div>
      <div class="studio-grid">
        ${studio.warmups
          .map(
            (w) => `
          <button class="studio-item" data-pick-warmup="${w.code}" type="button">
            <div>
              <div class="pill-row" style="margin-bottom:4px;">
                <span class="pill pill-amber" style="font-size:10.5px;padding:3px 8px;">${w.code}</span>
                <span class="muted">${escapeHtml(w.tag)}</span>
              </div>
              <h4>${escapeHtml(w.name)}</h4>
              <p>${escapeHtml(w.goal)}</p>
            </div>
            <span class="pill pill-coral">开练 →</span>
          </button>
        `
          )
          .join("")}
      </div>
    </div>

    <div>
      <div class="top-bar" style="margin-bottom:8px;">
        <h3 class="section-title">模块二 · 90 秒即兴实战</h3>
        <span class="pill pill-cobalt">5 种模式</span>
      </div>
      <div class="studio-grid">
        ${studio.practices
          .map(
            (pr) => `
          <button class="studio-item" data-pick-practice="${pr.code}" type="button">
            <div>
              <div class="pill-row" style="margin-bottom:4px;">
                <span class="pill pill-cobalt" style="font-size:10.5px;padding:3px 8px;">${pr.code}</span>
                <span class="muted">${escapeHtml(pr.tag)}</span>
              </div>
              <h4>${escapeHtml(pr.name)}</h4>
              <p>${escapeHtml(pr.goal)}</p>
            </div>
            <span class="pill pill-coral">实战 →</span>
          </button>
        `
          )
          .join("")}
      </div>
    </div>
  `;

  $root.querySelectorAll("[data-pick-warmup]").forEach((btn) => {
    btn.onclick = async () => {
      const code = btn.dataset.pickWarmup;
      const fresh = await apiGet(`/api/prompt/warmup/${code}`);
      state.activeCombo = {
        warmup: fresh,
        practice: state.activeCombo?.practice || state.bootstrap.daily_combo.practice,
      };
      state.warmupResult = null;
      openFlowView("warmup");
    };
  });

  $root.querySelectorAll("[data-pick-practice]").forEach((btn) => {
    btn.onclick = async () => {
      const code = btn.dataset.pickPractice;
      const fresh = await apiGet(`/api/prompt/practice/${code}`);
      state.activeCombo = {
        warmup: state.activeCombo?.warmup || state.bootstrap.daily_combo.warmup,
        practice: fresh,
      };
      state.warmupResult = null;
      openFlowView("practice");
    };
  });
}

/* ==========================================================================
   02 · WARM-UP VIEW (30 秒破冰 & 瞬时正反馈)
   ========================================================================== */

function renderWarmup() {
  const w = state.activeCombo.warmup;
  const res = state.warmupResult;
  state.cardIndex = 0;
  state.cardTimestampsMs = [];
  state.elapsedSec = 0;

  let stageHtml = "";
  if (w.code === "M01") {
    const first = w.cards[0];
    stageHtml = `
      <span id="m01-counter" class="pill pill-amber">第 1 / ${w.cards.length} 张 · 立刻喊出无关词！</span>
      <div id="m01-emoji" class="flash-emoji">${first.emoji}</div>
      <h2 id="m01-word" class="flash-word">${escapeHtml(first.word)}</h2>
      <p class="muted" style="margin:0;max-width:280px;">
        禁止说出原词，每 2.5 秒自动切卡，脱口而出任意无关词（如“挖掘机”）
      </p>
      <div class="bar-track" style="max-width:250px;">
        <div id="m01-cadence" class="bar-fill" style="width:10%;background:var(--accent-coral);"></div>
      </div>
    `;
  } else if (w.code === "M24") {
    stageHtml = `
      <span class="pill pill-emerald">${escapeHtml(w.title || "落地收尾朗读")}</span>
      <div class="sentence-list" id="m24-list">
        ${(w.sentences || [])
          .map((s, i) => `<div class="sentence-item ${i === 0 ? "active" : ""}" data-sidx="${i}">${i + 1}. ${escapeHtml(s)}</div>`)
          .join("")}
      </div>
      <div id="m24-cue" class="breath-cue">🌬️ 每读完一句，把气吐尽停顿 1 秒再读下一句</div>
    `;
  } else {
    stageHtml = `
      <span class="pill pill-cobalt">${escapeHtml(w.title || "绕口令开嗓聚焦")}</span>
      <h2 style="margin:6px 0;font-size:24px;line-height:1.5;font-weight:800;">${escapeHtml(w.text)}</h2>
      <p class="muted" style="margin:0;">30 秒内清晰连读 3 遍，不求极速但求字字清楚</p>
    `;
  }

  $root.innerHTML = `
    <header class="top-bar">
      <button id="btn-w-back" class="pill pill-sand" type="button">← 返回</button>
      <span style="font-size:14px;font-weight:700;">1/3 · 30秒破冰热身</span>
      <span id="w-timer" class="pill pill-coral tabular">00:30</span>
    </header>

    <div class="pill-row">
      ${["M01", "M24", "M02"]
        .map((c) => {
          const labels = { M01: "指物乱叫 M01", M24: "落地收尾 M24", M02: "绕口令 M02" };
          const cls = c === w.code ? "pill-coral-solid" : "pill-sand";
          return `<button class="pill ${cls}" data-switch-w="${c}" type="button">${labels[c]}</button>`;
        })
        .join("")}
    </div>

    <section class="stage-card">
      ${stageHtml}
    </section>

    ${
      res
        ? `
      <section class="card-emerald-soft">
        <div style="font-size:11.5px;font-weight:700;color:var(--status-emerald);margin-bottom:4px;">
          ✨ 瞬时正反馈达成 · ${escapeHtml(res.highlight_metric)}
        </div>
        <div style="font-size:15.5px;font-weight:800;margin-bottom:5px;">
          ${escapeHtml(res.badge_title)}
        </div>
        <p class="secondary" style="margin:0 0 12px;font-size:12.5px;">${escapeHtml(res.detail)}</p>
        <button id="btn-go-practice" class="btn-primary" type="button">
          顺滑进入 90 秒即兴实战 →
        </button>
      </section>
    `
        : ""
    }

    ${renderMicPermissionCard()}

    <section class="card" style="padding:16px;text-align:center;">
      <div class="waveform" id="w-wave">
        ${Array.from({ length: 15 }, () => `<div class="wave-bar"></div>`).join("")}
      </div>
      <div style="display:flex;flex-direction:column;gap:9px;margin-top:8px;">
        <button id="btn-w-record" class="btn-primary" type="button">
          🎙️ 开始 30 秒破冰录音
        </button>
        <div style="display:flex;gap:8px;justify-content:center;">
          <button id="btn-w-upload" class="btn-ghost" type="button" style="flex:1;">📁 上传本地音频测试</button>
          <button id="btn-w-skip" class="btn-ghost" type="button" style="flex:1;">跳过破冰 → 直接实战</button>
        </div>
      </div>
    </section>
  `;

  document.getElementById("btn-w-back").onclick = () => switchTab(state.tab);
  document.getElementById("btn-w-skip").onclick = () => openFlowView("practice");

  if (res) {
    document.getElementById("btn-go-practice").onclick = () => openFlowView("practice");
  }

  $root.querySelectorAll("[data-switch-w]").forEach((b) => {
    b.onclick = async () => {
      if (state.recording) return;
      const fresh = await apiGet(`/api/prompt/warmup/${b.dataset.switchW}`);
      state.activeCombo.warmup = fresh;
      state.warmupResult = null;
      renderWarmup();
    };
  });

  document.getElementById("btn-w-upload").onclick = () => {
    state.fileUploadContext = "warmup";
    $fileInput.value = "";
    $fileInput.click();
  };

  const recBtn = document.getElementById("btn-w-record");
  recBtn.onclick = async () => {
    if (!state.recording) {
      try {
        await beginWarmupRecording(w);
      } catch (e) {
        handleRecordingError(e);
      }
    } else {
      await finishWarmupRecording();
    }
  };
}

async function beginWarmupRecording(w) {
  const bars = Array.from(document.querySelectorAll("#w-wave .wave-bar"));
  const waveEl = document.getElementById("w-wave");
  const timerEl = document.getElementById("w-timer");
  const recBtn = document.getElementById("btn-w-record");

  state.cardIndex = 0;
  state.cardTimestampsMs = [0];
  state.elapsedSec = 0;

  await startMicCapture((vol, freq) => {
    bars.forEach((bar, i) => {
      const v = (freq[i % freq.length] || 0) / 255;
      const h = Math.max(6, Math.round(8 + v * 28));
      bar.style.height = `${h}px`;
    });
  });

  waveEl.classList.add("recording");
  recBtn.textContent = "⏹ 结束破冰 · 获取瞬时正反馈";

  // Mode-specific live cadence animation
  if (w.code === "M01") {
    const intervalMs = w.interval_ms || 2500;
    let tickStart = Date.now();
    state.flashTimerId = setInterval(() => {
      const since = Date.now() - tickStart;
      const bar = document.getElementById("m01-cadence");
      if (bar) bar.style.width = `${Math.min(100, Math.round((since / intervalMs) * 100))}%`;
      if (since >= intervalMs) {
        tickStart = Date.now();
        state.cardIndex = (state.cardIndex + 1) % w.cards.length;
        state.cardTimestampsMs.push(Date.now() - state.recStartMs);
        const card = w.cards[state.cardIndex];
        const cEl = document.getElementById("m01-counter");
        const eEl = document.getElementById("m01-emoji");
        const wEl = document.getElementById("m01-word");
        if (cEl) cEl.textContent = `第 ${state.cardIndex + 1} / ${w.cards.length} 张 · 立刻喊出无关词！`;
        if (eEl) eEl.textContent = card.emoji;
        if (wEl) wEl.textContent = card.word;
      }
    }, 100);
  } else if (w.code === "M24") {
    const total = (w.sentences || []).length || 4;
    const perSec = Math.max(4, Math.floor(28 / total));
    state.flashTimerId = setInterval(() => {
      const activeIdx = Math.min(total - 1, Math.floor(state.elapsedSec / perSec));
      document.querySelectorAll("#m24-list .sentence-item").forEach((el, i) => {
        el.classList.toggle("active", i === activeIdx);
      });
    }, 400);
  }

  state.timerId = setInterval(async () => {
    state.elapsedSec += 1;
    const left = Math.max(0, 30 - state.elapsedSec);
    if (timerEl) timerEl.textContent = formatMMSS(left);
    if (left <= 0) {
      await finishWarmupRecording();
    }
  }, 1000);
}

async function finishWarmupRecording() {
  const blob = await stopMicCapture();
  if (!blob || blob.size < 512) {
    showToast("录音时间过短，请至少发声 2 秒再结束。");
    renderWarmup();
    return;
  }
  await submitWarmupAudio(blob, "warmup.webm");
}

async function submitWarmupAudio(blobOrFile, filename) {
  const w = state.activeCombo.warmup;
  setAnalyzing(true, "正在生成破冰瞬时正反馈…", [
    "1/2 声学 VAD 提取反应延迟与句尾呼吸停顿",
    "2/2 语音转写与正向勋章判定",
  ]);
  try {
    const fd = new FormData();
    fd.append("audio", blobOrFile, filename);
    fd.append("warmup_type", w.code);
    fd.append("payload_json", JSON.stringify(w));
    fd.append("events_json", JSON.stringify({ card_timestamps_ms: state.cardTimestampsMs }));
    const res = await apiPostForm("/api/warmup/analyze", fd);
    state.warmupResult = res;
    setAnalyzing(false);
    renderWarmup();
    showToast("破冰正反馈已生成！");
  } catch (e) {
    setAnalyzing(false);
    showToast(`破冰分析失败：${e.message}`);
    renderWarmup();
  }
}

/* ==========================================================================
   03 · CORE PRACTICE VIEW (90 秒即兴实战)
   ========================================================================== */

function renderPractice() {
  const pr = state.activeCombo.practice;
  state.elapsedSec = 0;
  state.twistTriggered = false;
  state.twistEventMs = null;
  state.interruptTriggered = false;
  state.interruptEndMs = null;
  state.pausedForInterrupt = false;

  const isM10 = pr.code === "M10";
  const isM19 = pr.code === "M19";

  $root.innerHTML = `
    <header class="top-bar">
      <button id="btn-p-back" class="pill pill-sand" type="button">← 返回</button>
      <span class="pill pill-cobalt">${pr.code} · ${escapeHtml(pr.name)}</span>
      <span id="p-timer" class="pill pill-coral tabular">01:30</span>
    </header>

    <section class="card">
      <div class="top-bar" style="margin-bottom:6px;">
        <span class="muted">2/3 · 90 秒即兴实战 ${pr.framework ? `· ${escapeHtml(pr.framework)}` : ""}</span>
        <button id="btn-p-reroll" class="pill pill-sand" type="button" style="font-size:11px;padding:3px 9px;">换一题</button>
      </div>
      <h2 style="margin:0 0 8px;font-size:17.5px;line-height:1.4;font-weight:800;">
        ${escapeHtml(pr.title)}
      </h2>
      <p class="secondary" style="margin:0;font-size:13px;">${escapeHtml(pr.prompt)}</p>

      <div class="roadsign-grid" id="p-roadsigns">
        ${(pr.roadsigns || [])
          .map(
            (r, idx) => `
          <div class="roadsign ${idx === 0 ? "active" : ""}" data-ridx="${idx}">
            <strong>${escapeHtml(r.label)}</strong>
            <span>${escapeHtml(r.hint)}</span>
          </div>
        `
          )
          .join("")}
      </div>
    </section>

    ${renderMicPermissionCard()}

    <!-- Dynamic Intervention Banner (M10 / M19) -->
    <section id="p-dynamic-banner" class="card-amber hidden"></section>

    <section class="card mic-stage">
      <button id="btn-mic-orb" class="mic-orb-btn" type="button" aria-label="开始或停止录音">
        <span id="mic-orb-ring" class="mic-orb-ring"></span>
        <span id="mic-orb-core" class="mic-orb-core">🎙️</span>
      </button>
      <div id="p-status-title" style="font-size:15px;font-weight:800;">
        点击上方麦克风开始（或 5 秒读题准备）
      </div>
      <p id="p-status-sub" class="muted" style="margin:0;text-align:center;">
        红线提醒：绝不背稿，避免开场说“不好意思 / 没准备好”
      </p>

      ${
        isM10 || isM19
          ? `<button id="btn-trigger-event" class="btn-ghost hidden" type="button" style="margin-top:4px;">
              ⚡ 立即体验${isM10 ? "突发词注入" : "AI 插话打断"}（提前触发）
            </button>`
          : ""
      }
    </section>

    <div style="display:flex;flex-direction:column;gap:9px;">
      <button id="btn-p-primary" class="btn-primary" type="button">
        🎙️ 开始 90 秒即兴实战
      </button>
      <button id="btn-p-upload" class="btn-ghost" type="button">
        📁 上传本地音频文件直接验证 AI 切片报告
      </button>
    </div>
  `;

  document.getElementById("btn-p-back").onclick = () => switchTab(state.tab);
  document.getElementById("btn-p-reroll").onclick = async () => {
    if (state.recording) return;
    state.activeCombo.practice = await apiGet(`/api/prompt/practice/${pr.code}`);
    renderPractice();
  };

  document.getElementById("btn-p-upload").onclick = () => {
    state.fileUploadContext = "practice";
    $fileInput.value = "";
    $fileInput.click();
  };

  const toggleRecording = async () => {
    if (!state.recording) {
      try {
        await beginPracticeRecording(pr);
      } catch (e) {
        handleRecordingError(e);
      }
    } else {
      await finishPracticeRecording();
    }
  };

  document.getElementById("btn-mic-orb").onclick = toggleRecording;
  document.getElementById("btn-p-primary").onclick = toggleRecording;

  const triggerBtn = document.getElementById("btn-trigger-event");
  if (triggerBtn) {
    triggerBtn.onclick = () => {
      if (isM10 && !state.twistTriggered) fireM10Twist(pr);
      if (isM19 && !state.interruptTriggered) fireM19Interrupt(pr);
    };
  }
}

async function beginPracticeRecording(pr) {
  const timerEl = document.getElementById("p-timer");
  const titleEl = document.getElementById("p-status-title");
  const subEl = document.getElementById("p-status-sub");
  const primaryBtn = document.getElementById("btn-p-primary");
  const orbRing = document.getElementById("mic-orb-ring");
  const orbCore = document.getElementById("mic-orb-core");
  const triggerBtn = document.getElementById("btn-trigger-event");

  state.elapsedSec = 0;

  await startMicCapture((vol) => {
    if (orbRing && !state.pausedForInterrupt) {
      const scale = 1 + Math.min(0.45, vol * 1.4);
      orbRing.style.transform = `scale(${scale.toFixed(2)})`;
    }
  });

  if (orbCore) orbCore.textContent = "⏹";
  if (titleEl) titleEl.textContent = "正在录音 · 请直接切入主题！";
  if (subEl) subEl.textContent = "已录制 0 秒 · 讲满 5 秒后即可随时提交分析";
  if (primaryBtn) primaryBtn.textContent = "完成发言 · 生成 AI 切片报告";
  if (triggerBtn) triggerBtn.classList.remove("hidden");

  state.timerId = setInterval(async () => {
    if (state.pausedForInterrupt) return;
    state.elapsedSec += 1;
    const left = Math.max(0, 90 - state.elapsedSec);
    if (timerEl) timerEl.textContent = formatMMSS(left);
    if (subEl) subEl.textContent = `已录制 ${state.elapsedSec} 秒 · 保持呼吸停顿，绝不背稿`;

    // Advance roadsigns softly at 0-25s, 25-65s, 65-90s
    const activeIdx = state.elapsedSec < 25 ? 0 : state.elapsedSec < 65 ? 1 : 2;
    document.querySelectorAll("#p-roadsigns .roadsign").forEach((el, i) => {
      el.classList.toggle("active", i === activeIdx);
      el.classList.toggle("done", i < activeIdx);
    });

    // M10 dynamic surprise word injection
    if (pr.code === "M10" && !state.twistTriggered && state.elapsedSec >= (pr.inject_at_sec || 35)) {
      fireM10Twist(pr);
    }
    // M19 dynamic AI interruption
    if (pr.code === "M19" && !state.interruptTriggered && state.elapsedSec >= (pr.interrupt_at_sec || 32)) {
      fireM19Interrupt(pr);
    }

    if (left <= 0) {
      await finishPracticeRecording();
    }
  }, 1000);
}

function fireM10Twist(pr) {
  state.twistTriggered = true;
  state.twistEventMs = Date.now() - state.recStartMs;
  const banner = document.getElementById("p-dynamic-banner");
  if (!banner) return;
  banner.classList.remove("hidden");
  banner.innerHTML = `
    <div style="font-size:11.5px;font-weight:700;color:var(--status-amber);margin-bottom:4px;">
      ⚡ 突发词空降！（请在 10 秒内自然融入）
    </div>
    <div style="font-size:17px;font-weight:800;">
      突发融入词：【${escapeHtml(pr.inject_word || "咖啡杯")}】
    </div>
    <div class="secondary" style="font-size:12px;margin-top:3px;">
      用比喻或具体例子把“${escapeHtml(pr.inject_word || "咖啡杯")}”自然接进你的观点里！
    </div>
  `;
  if (navigator.vibrate) navigator.vibrate([100, 60, 100]);
  const triggerBtn = document.getElementById("btn-trigger-event");
  if (triggerBtn) triggerBtn.classList.add("hidden");
}

function fireM19Interrupt(pr) {
  state.interruptTriggered = true;
  state.pausedForInterrupt = true;
  const banner = document.getElementById("p-dynamic-banner");
  const orbBtn = document.getElementById("btn-mic-orb");
  const titleEl = document.getElementById("p-status-title");
  const triggerBtn = document.getElementById("btn-trigger-event");
  if (triggerBtn) triggerBtn.classList.add("hidden");

  // Mute mic track during TTS playback to prevent acoustic echo
  if (state.stream) state.stream.getAudioTracks().forEach((t) => (t.enabled = false));
  if (orbBtn) orbBtn.classList.add("paused");
  if (titleEl) titleEl.textContent = "🔊 AI 评审正在打断插话，请听完后复述控场…";

  const text = pr.interrupt_text || "等一下，我打断一下，你说的这个方案预算和排期怎么解决？";
  if (banner) {
    banner.classList.remove("hidden");
    banner.innerHTML = `
      <div style="font-size:11.5px;font-weight:700;color:var(--status-amber);margin-bottom:4px;">
        ⚡ ${escapeHtml(pr.interrupt_speaker || "AI 评审")} 突然插话打断！
      </div>
      <div style="font-size:14px;font-weight:700;line-height:1.45;margin-bottom:5px;">
        “${escapeHtml(text)}”
      </div>
      <div class="muted">接招策略：先肯定对方 → 提炼复述（Paraphrase）→ 礼貌拉回主线</div>
    `;
  }

  const resumeRecording = () => {
    if (!state.pausedForInterrupt) return;
    state.pausedForInterrupt = false;
    state.interruptEndMs = Date.now() - state.recStartMs;
    if (state.stream) state.stream.getAudioTracks().forEach((t) => (t.enabled = true));
    if (orbBtn) orbBtn.classList.remove("paused");
    if (titleEl) titleEl.textContent = "🎙️ 麦克风已恢复 · 现在用「肯定+复述」接住它！";
  };

  if (window.speechSynthesis) {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "zh-CN";
    utter.rate = 1.08;
    utter.onend = resumeRecording;
    utter.onerror = resumeRecording;
    window.speechSynthesis.speak(utter);
    // Safety timer in case TTS callback doesn't fire on headless/desktop
    setTimeout(resumeRecording, 6500);
  } else {
    setTimeout(resumeRecording, 3500);
  }
}

async function finishPracticeRecording() {
  const blob = await stopMicCapture();
  if (!blob || blob.size < 1000) {
    showToast("录音内容过短，请至少发言 5 秒后再提交分析。");
    renderPractice();
    return;
  }
  await submitPracticeAudio(blob, "practice.webm");
}

async function submitPracticeAudio(blobOrFile, filename) {
  const pr = state.activeCombo.practice;
  setAnalyzing(true, "AI 正在为你生成双切片报告…", [
    "1/3 本地声学 DSP 提取 VAD 静音谷底、语速与基频 F0",
    "2/3 qwen3.8-omni-flash 逐字保真转写（保留填充词）与语气诊断",
    "3/3 deepseek-v4.1-flash 拆解结构并由 ffmpeg 精准裁剪 2 段切片",
  ]);
  try {
    const fd = new FormData();
    fd.append("audio", blobOrFile, filename);
    fd.append("practice_type", pr.code);
    fd.append("payload_json", JSON.stringify(pr));
    fd.append(
      "events_json",
      JSON.stringify({
        inject_at_ms: state.twistEventMs,
        interrupt_end_ms: state.interruptEndMs,
      })
    );
    if (state.warmupResult) {
      fd.append("warmup_type", state.warmupResult.warmup_type);
      fd.append("warmup_metrics_json", JSON.stringify(state.warmupResult.metrics || {}));
    }

    const res = await apiPostForm("/api/practice/analyze", fd);
    state.feedbackData = res;
    state.selectedGood = "";
    state.selectedFocus = "";
    state.reflectionSaved = false;
    if (state.bootstrap && res.profile) {
      state.bootstrap.profile = res.profile;
    }
    setAnalyzing(false);
    openFlowView("feedback");
  } catch (e) {
    setAnalyzing(false);
    showToast(`分析失败：${e.message}`, 4000);
    renderPractice();
  }
}

/* ==========================================================================
   04 · AI SLICE FEEDBACK + 20s MICRO-REFLECTION VIEW
   ========================================================================== */

function renderFeedback() {
  const d = state.feedbackData;
  if (!d) return switchTab("home");
  const fb = d.ai_feedback || {};
  const sc = fb.scores || {};
  const ac = d.acoustic_summary || {};
  const alert = fb.pre_apology_alert || {};
  const struct = fb.structure_check || {};
  const special = fb.special_mode_check || {};
  const hi = (fb.clips && fb.clips.highlight) || {};
  const imp = (fb.clips && fb.clips.improve) || {};
  const omniDiag = ac.omni_vocal_diag || {};
  const xp = d.xp_gains || {};

  const pitchLabelMap = {
    balanced: "语调有起伏",
    flat: "语调偏平直",
    high_tense: "开场音高偏紧",
    unknown: "平稳",
  };
  const pitchTxt = omniDiag.pitch_impression || pitchLabelMap[ac.pitch_variation_level] || "自然";

  const goodOptions = ["切题干脆", "语速稳健", "句尾停顿自然", "接招从容", "有具体故事"];
  const focusOptions = ["戒除开场道歉", "减少“那个/然后”", "结论先行 BLUF", "结尾给行动请求", "放慢语速沉下来"];

  $root.innerHTML = `
    <header class="top-bar">
      <h1 class="page-title">AI 声文切片报告</h1>
      <span class="pill pill-emerald">3/3 · 60秒闭环</span>
    </header>

    ${
      alert.triggered
        ? `
      <section class="card-crimson" role="alert">
        <div style="font-size:12.5px;font-weight:800;color:var(--status-crimson);margin-bottom:4px;">
          🟥 气场红牌 · 检测到开场「预先道歉」
        </div>
        <div style="font-size:13px;line-height:1.5;color:var(--text-primary);">
          ${alert.phrase ? `命中原话：<strong>“${escapeHtml(alert.phrase)}”</strong>。` : ""}
          ${escapeHtml(alert.feedback || "开场预先道歉会引导听众放大你的失误，建议直接用结论开局。")}
        </div>
      </section>
    `
        : ""
    }

    <!-- 2x2 Four-Dimension Dashboard -->
    <section class="metrics-grid">
      <div class="metric-tile">
        <span class="m-label">流畅度</span>
        <span class="m-val tabular">${sc.fluency ?? 75}</span>
        <span class="m-sub" style="color:var(--status-emerald);">
          填充词 ${ac.filler_words_count ?? 0} 次 · 停顿 ${ac.valid_pause_count ?? 0} 处
        </span>
      </div>
      <div class="metric-tile">
        <span class="m-label">结构分</span>
        <span class="m-val tabular">${sc.structure ?? 75}</span>
        <span class="m-sub" style="color:var(--status-cobalt);">
          ${struct.bluf_first_10s ? "✓ 前10s直接切题" : "前10s略偏铺垫"}
        </span>
      </div>
      <div class="metric-tile">
        <span class="m-label">气场检测</span>
        <span class="m-val tabular">${sc.presence ?? 80}</span>
        <span class="m-sub" style="color:${alert.triggered ? "var(--status-crimson)" : "var(--status-emerald)"};">
          ${alert.triggered ? "触发预先道歉红牌" : "✓ 零预先道歉"}
        </span>
      </div>
      <div class="metric-tile">
        <span class="m-label">声音活力</span>
        <span class="m-val tabular">${sc.vocal_energy ?? 78}</span>
        <span class="m-sub" style="color:var(--status-amber);">
          ${ac.speech_rate_cpm || 0}${escapeHtml(ac.speech_rate_unit || "字/分")} · ${escapeHtml(pitchTxt)}
        </span>
      </div>
    </section>

    <!-- Overall & XP Gains -->
    <section class="card" style="padding:14px 16px;">
      <p style="margin:0 0 8px;font-size:13.5px;font-weight:600;line-height:1.5;">
        💡 ${escapeHtml(fb.overall_summary || "完成本次即兴输出！")}
      </p>
      ${
        omniDiag.sincerity_note
          ? `<p class="muted" style="margin:0 0 8px;line-height:1.45;">🎙️ 原生听觉评价：${escapeHtml(omniDiag.sincerity_note)}</p>`
          : ""
      }
      ${
        special.note
          ? `<p class="muted" style="margin:0 0 8px;line-height:1.45;">🎯 专项观察：${escapeHtml(special.note)}</p>`
          : ""
      }
      <div class="pill-row">
        <span class="pill pill-amber">+${xp.agility || 0} 敏捷</span>
        <span class="pill pill-cobalt">+${xp.structure || 0} 结构</span>
        <span class="pill pill-emerald">+${xp.composure || 0} 控场</span>
      </div>
    </section>

    <!-- Slice 1: Highlight Audio Clip -->
    <section class="card-emerald">
      <div class="top-bar">
        <span class="pill pill-emerald">✨ 高光切片 · 必听</span>
        <span class="muted tabular">${formatMMSS((hi.start_ms || 0) / 1000)} – ${formatMMSS((hi.end_ms || 0) / 1000)} (${hi.duration_s || 0}s)</span>
      </div>
      <div class="slice-player emerald">
        ${
          d.highlight_clip_url
            ? `<audio controls preload="metadata" src="${d.highlight_clip_url}"></audio>`
            : `<span class="muted">切片音频暂不可用</span>`
        }
      </div>
      ${hi.text ? `<p class="muted" style="margin:0 0 6px;">“${escapeHtml(hi.text)}”</p>` : ""}
      <p class="secondary" style="margin:0;">${escapeHtml(hi.reason || "这一段节奏稳健、表达清晰！")}</p>
    </section>

    <!-- Slice 2: Single Improve Audio Clip + AI Rewrite Demo -->
    <section class="card">
      <div class="top-bar">
        <span class="pill pill-coral">🎯 唯一优化切片</span>
        <span class="muted tabular">${formatMMSS((imp.start_ms || 0) / 1000)} – ${formatMMSS((imp.end_ms || 0) / 1000)} (${imp.duration_s || 0}s)</span>
      </div>
      <div class="slice-player coral">
        ${
          d.improve_clip_url
            ? `<audio controls preload="metadata" src="${d.improve_clip_url}"></audio>`
            : `<span class="muted">切片音频暂不可用</span>`
        }
      </div>
      <p class="secondary" style="margin:0;">${escapeHtml(imp.issue || "建议减少冗余铺垫，直奔核心观点。")}</p>
      <div class="rewrite-box">
        <div class="rw-head">
          <span class="muted" style="font-weight:700;color:var(--text-secondary);">AI 精简改写示范（可直接大声跟读一遍）</span>
          <button id="btn-speak-demo" class="pill pill-sand" type="button" style="font-size:11px;padding:3px 9px;">🔊 听示范</button>
        </div>
        <p>“${escapeHtml(imp.rewrite_demo || "先说结论：项目目前进展顺利，接下来我们聚焦最核心的一步推进。")}”</p>
      </div>
    </section>

    <!-- Collapsible Full Verbatim Transcript (Filler Words Highlighted) -->
    <details class="card" style="padding:14px 16px;">
      <summary style="font-size:13px;font-weight:700;cursor:pointer;list-style:none;">
        📝 查看完整保真转写（保留填充词 · ${(ac.filler_details || []).join("、") || "零填充词"}） ▾
      </summary>
      <p class="secondary" style="margin:10px 0 0;font-size:13px;line-height:1.65;">
        ${highlightFillers(d.transcript || "（无文本）")}
      </p>
      <p class="muted" style="margin:8px 0 0;font-size:11px;">
        引擎：${escapeHtml((fb.model_meta && fb.model_meta.asr_engine) || "")} + ${escapeHtml((fb.model_meta && fb.model_meta.text_engine) || "")}
      </p>
    </details>

    <!-- 20s Micro-Reflection -->
    <section class="card" id="reflect-card">
      <h3 class="section-title" style="margin-bottom:4px;">✍️ 20 秒微自省（自动归档至本周复盘）</h3>
      <p class="muted" style="margin:0 0 10px;">点选或写 1 句话，把今天的进步刻进肌肉记忆</p>

      <div style="font-size:12px;font-weight:700;color:var(--status-emerald);">今天做得最好的 1 点：</div>
      <div class="chip-group" id="good-chips">
        ${goodOptions.map((t) => `<button type="button" class="chip" data-good="${t}">${t}</button>`).join("")}
      </div>
      <input id="input-good" class="text-input" placeholder="或输入自定义亮点…" value="${escapeHtml(state.selectedGood)}" />

      <div style="font-size:12px;font-weight:700;color:var(--accent-coral);margin-top:12px;">明天想专注改进的 1 个词 / 维度：</div>
      <div class="chip-group" id="focus-chips">
        ${focusOptions.map((t) => `<button type="button" class="chip" data-focus="${t}">${t}</button>`).join("")}
      </div>
      <input id="input-focus" class="text-input" placeholder="或输入明天专注点…" value="${escapeHtml(state.selectedFocus)}" />
    </section>

    <button id="btn-save-reflect" class="btn-primary" type="button">
      保存微自省 · 点亮今日能量环 🎉
    </button>
    <button id="btn-back-home" class="btn-secondary" type="button">返回首页</button>
  `;

  // Demo TTS playback
  const speakBtn = document.getElementById("btn-speak-demo");
  if (speakBtn) {
    speakBtn.onclick = () => {
      if (!window.speechSynthesis) {
        showToast("当前浏览器不支持语音合成朗读。");
        return;
      }
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(imp.rewrite_demo || "");
      u.lang = "zh-CN";
      window.speechSynthesis.speak(u);
    };
  }

  // Chip selectors
  const inputGood = document.getElementById("input-good");
  const inputFocus = document.getElementById("input-focus");

  $root.querySelectorAll("[data-good]").forEach((btn) => {
    btn.onclick = () => {
      $root.querySelectorAll("[data-good]").forEach((x) => x.classList.remove("selected-good"));
      btn.classList.add("selected-good");
      inputGood.value = btn.dataset.good;
    };
  });
  $root.querySelectorAll("[data-focus]").forEach((btn) => {
    btn.onclick = () => {
      $root.querySelectorAll("[data-focus]").forEach((x) => x.classList.remove("selected-focus"));
      btn.classList.add("selected-focus");
      inputFocus.value = btn.dataset.focus;
    };
  });

  document.getElementById("btn-save-reflect").onclick = async () => {
    const good = inputGood.value.trim() || "顺利完成了今天的 3 分钟开口闭环";
    const focus = inputFocus.value.trim() || "句尾停顿吸气，减少填充词";
    try {
      const res = await apiPostJson(`/api/sessions/${d.session_id}/reflect`, {
        reflection_good: good,
        reflection_next_focus: focus,
      });
      if (state.bootstrap && res.profile) state.bootstrap.profile = res.profile;
      showToast("微自省已归档！今日能量环已点亮 🎉");
      await loadBootstrap();
      switchTab("home");
    } catch (e) {
      showToast(`保存失败：${e.message}`);
    }
  };

  document.getElementById("btn-back-home").onclick = async () => {
    await loadBootstrap();
    switchTab("home");
  };
}

/* ==========================================================================
   05 · WEEKLY REVIEW VIEW (周度 5 分钟成长对比卡)
   ========================================================================== */

function renderWeekly() {
  const w = state.weekly;
  if (!w) return;

  const dayNames = ["一", "二", "三", "四", "五", "六", "日"];
  const startDt = new Date(w.week_start + "T00:00:00");
  const practicedSet = new Set(w.practiced_days || []);
  const todayStr = new Date().toISOString().slice(0, 10);

  const calendarHtml = dayNames
    .map((dn, idx) => {
      const d = new Date(startDt);
      d.setDate(startDt.getDate() + idx);
      const iso = d.toISOString().slice(0, 10);
      const done = practicedSet.has(iso);
      const isToday = iso === todayStr;
      return `
        <div class="day-col">
          <span>${dn}</span>
          <div class="day-dot ${done ? "done" : ""} ${isToday ? "today" : ""}">${done ? "✓" : "·"}</div>
        </div>
      `;
    })
    .join("");

  if (!w.session_count) {
    $root.innerHTML = `
      <header class="top-bar">
        <div>
          <h1 class="page-title">本周 5 分钟复盘</h1>
          <p class="brand-sub">对比周初与周末切片，看见真实进步</p>
        </div>
        <span class="pill pill-sand">本周 0/7 天</span>
      </header>
      <section class="card"><div class="week-strip">${calendarHtml}</div></section>
      <section class="card" style="text-align:center;padding:28px 20px;">
        <div style="font-size:42px;margin-bottom:8px;">🎙️</div>
        <h3 style="margin:0 0 6px;">还没有本周练习记录</h3>
        <p class="secondary" style="margin:0 0 16px;">${escapeHtml(w.ai_weekly_advice)}</p>
        <button id="btn-empty-start" class="btn-primary" type="button">去完成首次 3 分钟闭环</button>
      </section>
    `;
    document.getElementById("btn-empty-start").onclick = () => switchTab("home");
    return;
  }

  const sm = w.summary_metrics;
  const cmp = w.highlight_compare;
  const deltaBadge = (a, b) => {
    const diff = b - a;
    if (diff > 0) return `<span class="pill pill-emerald">+${diff} ↑</span>`;
    if (diff < 0) return `<span class="pill pill-amber">${diff}</span>`;
    return `<span class="pill pill-sand">持平</span>`;
  };

  $root.innerHTML = `
    <header class="top-bar">
      <div>
        <h1 class="page-title">本周 5 分钟复盘</h1>
        <p class="brand-sub">对比周初与周末切片，看见真实进步</p>
      </div>
      <span class="pill pill-emerald tabular">本周 ${sm.days_active}/7 天</span>
    </header>

    <section class="card">
      <div class="week-strip">${calendarHtml}</div>
    </section>

    <section class="card">
      <div class="top-bar" style="margin-bottom:8px;">
        <h3 class="section-title">4 项指标本周变化</h3>
        <span class="muted">共完成 ${sm.session_count} 场实战</span>
      </div>
      <div class="delta-row">
        <span>流畅度</span>
        <div class="pill-row">
          <strong class="tabular">${sm.fluency.start} → ${sm.fluency.end}</strong>
          ${deltaBadge(sm.fluency.start, sm.fluency.end)}
        </div>
      </div>
      <div class="delta-row">
        <span>结构分</span>
        <div class="pill-row">
          <strong class="tabular">${sm.structure.start} → ${sm.structure.end}</strong>
          ${deltaBadge(sm.structure.start, sm.structure.end)}
        </div>
      </div>
      <div class="delta-row">
        <span>声音活力</span>
        <div class="pill-row">
          <strong class="tabular">${sm.vocal_energy.start} → ${sm.vocal_energy.end}</strong>
          ${deltaBadge(sm.vocal_energy.start, sm.vocal_energy.end)}
        </div>
      </div>
      <div class="delta-row">
        <span>气场（零预先道歉）</span>
        <span class="pill pill-amber tabular">${sm.zero_pre_apology_sessions}/${sm.session_count} 场零红牌</span>
      </div>
    </section>

    <section class="card">
      <h3 class="section-title" style="margin-bottom:10px;">🎧 周初 vs 最新 高光切片对比</h3>
      <div class="card-sand" style="margin-bottom:8px;">
        <div class="top-bar" style="margin-bottom:6px;">
          <span style="font-size:12.5px;font-weight:700;">周初 · ${escapeHtml(cmp.early.practice_type)}</span>
          <span class="muted tabular">${cmp.early.date}</span>
        </div>
        ${
          cmp.early.clip_url
            ? `<audio controls preload="metadata" src="${cmp.early.clip_url}" style="width:100%;height:34px;"></audio>`
            : `<span class="muted">无切片音频</span>`
        }
      </div>
      <div class="card-emerald-soft">
        <div class="top-bar" style="margin-bottom:6px;">
          <span style="font-size:12.5px;font-weight:700;color:var(--status-emerald);">最新 · ${escapeHtml(cmp.latest.practice_type)}</span>
          <span class="muted tabular">${cmp.latest.date}</span>
        </div>
        ${
          cmp.latest.clip_url
            ? `<audio controls preload="metadata" src="${cmp.latest.clip_url}" style="width:100%;height:34px;"></audio>`
            : `<span class="muted">无切片音频</span>`
        }
      </div>
    </section>

    <section class="card" style="background:var(--accent-coral-soft);border-color:rgba(232,93,63,0.25);">
      <div class="top-bar" style="margin-bottom:6px;">
        <span style="font-size:12.5px;font-weight:800;color:var(--accent-coral);">🤖 AI 下周定制训练建议</span>
        <button id="btn-refresh-weekly" class="pill" style="background:#fff;color:var(--accent-coral);font-size:11px;" type="button">↻ 刷新</button>
      </div>
      <p style="margin:0;font-size:13.5px;line-height:1.55;">${escapeHtml(w.ai_weekly_advice)}</p>
    </section>

    <section class="card">
      <h3 class="section-title" style="margin-bottom:10px;">历史练习与微自省归档</h3>
      <div style="display:flex;flex-direction:column;gap:10px;">
        ${(w.recent_sessions || [])
          .map((s) => {
            const sc = (s.ai_feedback && s.ai_feedback.scores) || {};
            return `
            <div class="card-sand" style="padding:11px 13px;">
              <div class="top-bar" style="margin-bottom:4px;">
                <span style="font-size:13px;font-weight:700;">${escapeHtml(s.practice_type)} · ${escapeHtml((s.prompt_payload && s.prompt_payload.title) || "即兴练习")}</span>
                <span class="muted tabular">${s.session_date}</span>
              </div>
              <div class="muted tabular" style="margin-bottom:5px;">
                流畅 ${sc.fluency ?? "-"} · 结构 ${sc.structure ?? "-"} · 气场 ${sc.presence ?? "-"} · 活力 ${sc.vocal_energy ?? "-"}
              </div>
              ${
                s.reflection_good || s.reflection_next_focus
                  ? `<div style="font-size:12px;color:var(--text-secondary);">
                      ✓ ${escapeHtml(s.reflection_good || "-")} &nbsp;|&nbsp; 🎯 ${escapeHtml(s.reflection_next_focus || "-")}
                    </div>`
                  : ""
              }
            </div>
          `;
          })
          .join("")}
      </div>
    </section>
  `;

  const refBtn = document.getElementById("btn-refresh-weekly");
  if (refBtn) {
    refBtn.onclick = async () => {
      refBtn.textContent = "生成中…";
      state.weekly = await apiGet("/api/weekly-report?refresh=true");
      renderWeekly();
      showToast("周度建议已更新！");
    };
  }
}

/* ==========================================================================
   FILE UPLOAD TEST HOOK & INIT
   ========================================================================== */

$fileInput.addEventListener("change", async (e) => {
  const file = e.target.files && e.target.files[0];
  if (!file) return;
  if (state.fileUploadContext === "warmup") {
    await submitWarmupAudio(file, file.name);
  } else if (state.fileUploadContext === "practice") {
    await submitPracticeAudio(file, file.name);
  }
});

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

(async function init() {
  try {
    await loadBootstrap();
    render();
  } catch (e) {
    $root.innerHTML = `<div class="card"><h3>无法连接本地后端服务</h3><p class="secondary">${escapeHtml(e.message)}</p></div>`;
  }
})();
