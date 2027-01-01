/* ==========================================================================
   即席 iTALK — Auth Gate · 3×3 Gesture Pad · Guest Trial (v1)
   Loaded BEFORE app.js. Exposes window.__iTALK_AUTH__.

   Design notes
   - Landing shows only the brand + 登录 / 注册 / 游客. Login auto-submits when a
     gesture completes; admin logins then ask for ADMIN_TOKEN (2-step).
   - Authentication state transitions (login / signup / admin token / pending
     approval) reload the page so the app always boots against a fresh session
     and no stale user state can leak between accounts.
   - Guest trial never calls /api/bootstrap or any analyze endpoint. The 90s
     practice WAV lives only in browser memory and is replayed through a
     URL.createObjectURL() blob URL that is revoked when leaving the trial.
   - Auth endpoints (/api/auth/*) are called directly here, never through
     app.js, so a 401 from them can never trigger the "session expired" path.
   ========================================================================== */

(function () {
  "use strict";

  const LAST_IDENTIFIER_KEY = "italk_last_identifier";
  const PENDING_POLL_MS = 8000;
  const MIN_GESTURE_POINTS = 4;

  /* ------------------------------------------------------------------------
     DOM refs & state
     ------------------------------------------------------------------------ */

  const els = {
    gate: null,
    gateInner: null,
    guestView: null,
    toast: null,
  };

  const authState = {
    view: "loading",
    session: null,
    gateVisible: false,
    viewError: "",
    bootError: "",
    busy: false,
    loginIdentifier: "",
    loginGesture: null,
    rememberEmail: true,
    loginLockUntil: 0,
    loginLockTimerId: null,
    adminChallenge: null, // { challenge, identifier } — kept in memory only, never rendered
    signup: freshSignupState(),
    forgot: freshForgotState(),
    pad: null,
    guestAvailable: null, // null = unknown, true/false = server truth
    guestChecked: false,
    guestFetching: false,
    guestStarting: false,
    guestNotice: null,
    signupSending: false,
    forgotSending: false,
    pendingChecking: false,
    pendingPollId: null,
    cooldownTickId: null,
    landingMotionPaused: false,
    // Local sandbox only (ITALK_LOCAL_AUTO_LOGIN=1 on a local SQLite server).
    localAutoLogin: false,
    localAutoLoginSuppressed: false,
    isSandbox: false,
    autoLoginBusy: false,
  };

  function freshSignupState() {
    return {
      invite: "",
      email: "",
      code: "",
      codeSent: false,
      devCode: "",
      cooldownUntil: 0,
      first: null,
      second: null,
    };
  }

  function freshForgotState() {
    return {
      email: "",
      code: "",
      codeSent: false,
      devCode: "",
      cooldownUntil: 0,
      first: null,
      second: null,
    };
  }

  const guest = {
    active: false,
    phase: "idle", // intro | warmup_running | warmup_done | practice_ready | practice_recording | practice_done
    combo: null,
    warmupSec: 30,
    practiceSec: 90,
    notice: "",
    guestTrialId: null,
    timerId: null,
    warmupStartedAt: 0,
    lastCardIndex: -1,
    practiceElapsedBaseMs: 0,
    practiceRunningSince: 0,
    paused: false,
    m10Triggered: false,
    m19Triggered: false,
    m19ResumeTimer: null,
    audioBlob: null,
    audioUrl: null,
    audioSec: 0,
    micError: null,
    busy: false,
    finishing: false,
    recording: false,
  };

  /* ------------------------------------------------------------------------
     Small utilities
     ------------------------------------------------------------------------ */

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => {
      switch (ch) {
        case "&":
          return "&amp;";
        case "<":
          return "&lt;";
        case ">":
          return "&gt;";
        case '"':
          return "&quot;";
        case "'":
          return "&#39;";
        default:
          return ch;
      }
    });
  }

  const ICON_PATHS = {
    brandWave:
      '<path d="M5 12v0"/><path d="M9 8v8"/><path d="M13 5v14"/><path d="M17 9v6"/><path d="M21 12v0"/>',
    mail: '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M4 7l8 6 8-6"/>',
    lock: '<rect x="5" y="10" width="14" height="10" rx="2.5"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10"/>',
    shield: '<path d="M12 3l7 3v5c0 4.8-3 8.5-7 10-4-1.5-7-5.2-7-10V6l7-3z"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v4.5l3 1.8"/>',
    sparkles:
      '<path d="M12 3l1.7 4.8L18.5 9.5l-4.8 1.7L12 16l-1.7-4.8L5.5 9.5l4.8-1.7L12 3z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16z"/>',
    arrowRight: '<path d="M5 12h14"/><path d="M13 6l6 6-6 6"/>',
    arrowLeft: '<path d="M19 12H5"/><path d="M11 6l-6 6 6 6"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    refresh: '<path d="M20 5v5h-5"/><path d="M19.5 10A8 8 0 1 0 20 14"/>',
    alertTriangle:
      '<path d="M12 3.5L21 19H3L12 3.5z"/><path d="M12 9.5v4.5"/><circle cx="12" cy="16.5" r=".7" fill="currentColor" stroke="none"/>',
    volume:
      '<path d="M11 5L6 9H3v6h3l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 6a8.5 8.5 0 0 1 0 12"/>',
    stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor" stroke="none"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0"/><path d="M12 17.5v3.5M9 21h6"/>',
    boltFill:
      '<path fill="currentColor" stroke="none" d="M13.5 2L5 13.2h5.5L9.4 22 19 10.6h-5.6L13.5 2z"/>',
    play: '<path d="M7 4.5v15l12-7.5-12-7.5z" fill="currentColor" stroke="none"/>',
    pause: '<rect x="6" y="5" width="4" height="14" rx="1" fill="currentColor" stroke="none"/><rect x="14" y="5" width="4" height="14" rx="1" fill="currentColor" stroke="none"/>',
    eye: '<path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5-9.5-6.5-9.5-6.5z"/><circle cx="12" cy="12" r="2.8"/>',
    eyeOff: '<path d="M3 3l18 18"/><path d="M10.6 10.6a2.8 2.8 0 0 0 3.8 3.8"/><path d="M9.9 5.3A9.8 9.8 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-3.2 4.1"/><path d="M6.4 6.4A17 17 0 0 0 2.5 12s3.5 6.5 9.5 6.5a9.7 9.7 0 0 0 3.6-.7"/>',
    users:
      '<circle cx="9" cy="8" r="3.2"/><path d="M2.8 19c.8-3 3.1-4.6 6.2-4.6s5.4 1.6 6.2 4.6"/><path d="M16 5.2a3 3 0 0 1 0 5.8"/><path d="M17.4 14.6c1.9.5 3.2 1.9 3.8 4.4"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M11.2 12.2L20 3.5"/><path d="M16.5 7l2.5 2.5"/><path d="M13.8 9.7l2 2"/>',
    logout:
      '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M14 8l4 4-4 4"/><path d="M18 12H9"/>',
    user: '<circle cx="12" cy="8.2" r="3.6"/><path d="M5.2 19.2c1.2-3.2 3.8-4.8 6.8-4.8s5.6 1.6 6.8 4.8"/>',
    messageAlert:
      '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v8A2.5 2.5 0 0 1 17.5 17H9l-4.5 3.5V6.5z"/><path d="M12 8v3.5"/><circle cx="12" cy="14" r=".6" fill="currentColor"/>',
    wind: '<path d="M3 9.5h11.5a2.5 2.5 0 1 0-2.5-2.5"/><path d="M3 13.5h15a2.5 2.5 0 1 1-2.5 2.5"/><path d="M3 17.5h7.5"/>',
    mouth:
      '<path d="M20 11.5a7.5 7.5 0 0 1-11.2 6.5L4 19.5l1.5-4.3A7.5 7.5 0 1 1 20 11.5z"/><path d="M9 11.5v.01"/><path d="M12 9.5v4"/><path d="M15 11.5v.01"/>',
  };

  function ic(name, size = 18) {
    const s = Number(size) || 18;
    return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${ICON_PATHS[name] || ""}</svg>`;
  }

  function formatClock(ms) {
    const total = Math.max(0, Math.ceil(Number(ms || 0) / 1000));
    const mm = String(Math.floor(total / 60)).padStart(2, "0");
    const ss = String(total % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function formatTimeOfDay(date) {
    const d = date instanceof Date ? date : new Date(date);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function isValidEmail(value) {
    return /^[^\s@]+@[^\s@]+$/.test(String(value || "").trim());
  }

  function getInviteParam() {
    try {
      return (new URLSearchParams(window.location.search).get("invite") || "").trim();
    } catch {
      return "";
    }
  }

  function getLastIdentifier() {
    try {
      const v = window.localStorage.getItem(LAST_IDENTIFIER_KEY);
      return typeof v === "string" ? v.trim() : "";
    } catch {
      return "";
    }
  }

  function saveLastIdentifier(identifier) {
    const value = String(identifier || "").trim();
    if (!value || value.indexOf("@") === -1) return; // only remember emails; never ADMIN_JZ
    try {
      window.localStorage.setItem(LAST_IDENTIFIER_KEY, value);
    } catch {}
  }

  function clearLastIdentifier() {
    try {
      window.localStorage.removeItem(LAST_IDENTIFIER_KEY);
    } catch {}
  }

  function retryWaitSeconds(err, fallback = 60) {
    const n = Number(err && err.retryAfter);
    return Number.isFinite(n) && n > 0 ? Math.min(600, Math.ceil(n)) : fallback;
  }

  function patternsEqual(a, b) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
      if (Number(a[i]) !== Number(b[i])) return false;
    }
    return true;
  }

  function vibrate(pattern) {
    try {
      if (navigator.vibrate) navigator.vibrate(pattern);
    } catch {}
  }

  function showAuthToast(message, ms = 2800) {
    if (!els.toast) return;
    els.toast.textContent = String(message || "");
    els.toast.classList.remove("hidden");
    clearTimeout(showAuthToast._t);
    showAuthToast._t = setTimeout(() => {
      if (els.toast) els.toast.classList.add("hidden");
    }, ms);
  }

  /* ------------------------------------------------------------------------
     Network: auth/session/guest JSON helpers with {detail, code, Retry-After}
     ------------------------------------------------------------------------ */

  async function requestJson(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const hasBody = options.body !== undefined;
    let res;
    try {
      res = await fetch(url, {
        method,
        credentials: "same-origin",
        cache: "no-store",
        headers: hasBody ? { "Content-Type": "application/json", ...(options.headers || {}) } : options.headers || {},
        body: hasBody ? JSON.stringify(options.body) : undefined,
      });
    } catch (cause) {
      const err = new Error("网络连接失败，请确认本地服务已启动后重试");
      err.status = 0;
      err.code = "NETWORK_ERROR";
      err.cause = cause;
      throw err;
    }

    let text = "";
    try {
      text = await res.text();
    } catch {}
    let payload = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = null;
      }
    }

    if (!res.ok) {
      let detail = "";
      if (payload && payload.detail !== undefined) {
        detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
      }
      if (!detail) detail = text && !payload ? text.slice(0, 300) : "";
      if (!detail) detail = `请求失败（HTTP ${res.status}）`;
      const err = new Error(detail);
      err.status = res.status;
      err.code = payload && payload.code ? String(payload.code) : null;
      const retryAfter = res.headers.get("Retry-After");
      if (retryAfter) {
        const n = Number(retryAfter);
        err.retryAfter = Number.isFinite(n) ? n : retryAfter;
      }
      throw err;
    }
    return payload || {};
  }

  function errorMessage(err) {
    let msg = err && err.message ? String(err.message) : "操作失败，请稍后重试";
    const n = Number(err && err.retryAfter);
    if (err && err.retryAfter !== undefined && Number.isFinite(n) && n > 0 && !/秒/.test(msg)) {
      msg += `（约 ${Math.ceil(n)} 秒后可重试）`;
    }
    return msg;
  }

  function fallbackTrial() {
    return {
      seat_limit: 20,
      seats_taken: 0,
      seats_remaining: 20,
      signup_open: true,
      guest_available: true,
      invite_expires_at: null,
    };
  }

  function normalizeTrial(raw, fallback) {
    const base = fallback && typeof fallback === "object" ? fallback : fallbackTrial();
    const t = raw && typeof raw === "object" ? raw : {};
    const limit = Number.isFinite(Number(t.seat_limit)) ? Number(t.seat_limit) : Number(base.seat_limit ?? 20);
    const taken = Number.isFinite(Number(t.seats_taken)) ? Number(t.seats_taken) : Number(base.seats_taken ?? 0);
    let remaining;
    if (Number.isFinite(Number(t.seats_remaining))) remaining = Number(t.seats_remaining);
    else if (base.seats_remaining !== undefined && t.seat_limit === undefined && t.seats_taken === undefined) remaining = Number(base.seats_remaining);
    else remaining = Math.max(0, limit - taken);
    return {
      seat_limit: limit,
      seats_taken: taken,
      seats_remaining: Math.max(0, remaining),
      signup_open: t.signup_open !== undefined ? !!t.signup_open : base.signup_open !== false,
      guest_available: t.guest_available !== undefined ? !!t.guest_available : base.guest_available !== false,
      invite_expires_at: t.invite_expires_at !== undefined ? t.invite_expires_at : base.invite_expires_at ?? null,
    };
  }

  function normalizeSession(raw) {
    const s = raw && typeof raw === "object" ? raw : {};
    const account = s.account && typeof s.account === "object" ? s.account : null;
    const localAutoLogin = !!s.local_auto_login;
    const suppressed = !!s.local_auto_login_suppressed;
    return {
      authenticated: !!s.authenticated,
      account,
      trial: normalizeTrial(s.trial, fallbackTrial()),
      is_admin: !!(s.is_admin || (account && account.role === "admin")),
      is_sandbox: !!(s.is_sandbox || (account && account.id === "test-sandbox-user")),
      local_auto_login: localAutoLogin,
      local_auto_login_suppressed: suppressed,
    };
  }

  function fallbackSession() {
    return normalizeSession({ authenticated: false, trial: fallbackTrial() });
  }

  function currentSession() {
    return authState.session || fallbackSession();
  }

  function isActiveShape(s) {
    return !!(s && s.authenticated && s.account && (s.account.status === "active" || !s.account.status));
  }

  function isPendingShape(s) {
    return !!(s && s.authenticated && s.account && s.account.status === "pending_review");
  }

  function isSignupOpen(session) {
    const s = session || currentSession();
    const t = s.trial || fallbackTrial();
    return t.signup_open !== false && Number(t.seats_remaining) > 0;
  }

  function signupClosedReason(session) {
    const s = session || currentSession();
    const t = s.trial || fallbackTrial();
    // The backend folds "seats full" into signup_open=false, so check seats first.
    if (Number(t.seats_remaining) <= 0) return "本轮名额已满";
    if (t.signup_open === false) return "本轮暂未开放报名";
    return "";
  }

  async function fetchSession() {
    return normalizeSession(await requestJson("/api/auth/session"));
  }

  async function refreshSessionQuietly() {
    try {
      const s = await fetchSession();
      if (!s.authenticated) authState.session = s;
      return s;
    } catch {
      return null;
    }
  }

  /* ------------------------------------------------------------------------
     Scroll lock & gate visibility
     ------------------------------------------------------------------------ */

  function syncScrollLock() {
    const locked = !!authState.gateVisible || !!guest.active;
    try {
      document.documentElement.classList.toggle("auth-locked", locked);
    } catch {}
    // Keep the app shell (nav, hidden pages, test workbench) out of the tab order and
    // accessibility tree while the gate or the guest view is acting as a modal surface.
    try {
      const viewport = document.querySelector(".app-viewport");
      if (viewport) {
        if (locked) viewport.setAttribute("inert", "");
        else viewport.removeAttribute("inert");
      }
    } catch {}
  }

  function hideGate() {
    authState.gateVisible = false;
    authState.view = "idle";
    clearPendingPoll();
    stopLoginLockTimer();
    if (els.gate) els.gate.classList.add("hidden");
    syncScrollLock();
  }

  function revealGate() {
    authState.gateVisible = true;
    if (els.gate) els.gate.classList.remove("hidden");
    syncScrollLock();
  }

  /* ------------------------------------------------------------------------
     Routing: boot, re-check, unauthorized, logout
     ------------------------------------------------------------------------ */

  function hardReload() {
    try {
      window.sessionStorage.removeItem("italk_auth_reload_ts");
    } catch {}
    window.location.reload();
  }

  function tryReload() {
    try {
      const last = Number(window.sessionStorage.getItem("italk_auth_reload_ts") || "0");
      if (Date.now() - last < 4000) return false;
      window.sessionStorage.setItem("italk_auth_reload_ts", String(Date.now()));
    } catch {}
    window.location.reload();
    return true;
  }

  function defaultGateView(session) {
    const invite = getInviteParam();
    if (invite && isSignupOpen(session)) {
      if (!authState.signup.invite) authState.signup.invite = invite;
      return "signup";
    }
    return "landing";
  }

  function showLoading() {
    revealGate();
    stopLoginLockTimer();
    authState.view = "loading";
    authState.viewError = "";
    clearPendingPoll();
    if (!els.gateInner) return;
    els.gateInner.innerHTML = `
      <div class="auth-card auth-card-status" aria-busy="true">
        ${topbarHtml(null)}
        <div class="auth-card-body">
          <div class="auth-loading" role="status" aria-live="polite">
            <div class="spinner" aria-hidden="true"></div>
            <p>正在确认登录状态…</p>
          </div>
        </div>
      </div>`;
    try {
      els.gate.scrollTop = 0;
    } catch {}
  }

  function showSessionError(err) {
    revealGate();
    authState.view = "error";
    authState.bootError = errorMessage(err);
    clearPendingPoll();
    renderGateView("error");
  }

  function showPending(session) {
    authState.session = session || currentSession();
    revealGate();
    authState.view = "pending";
    authState.viewError = "";
    renderGateView("pending");
  }

  function showBlocked(session) {
    authState.session = session || currentSession();
    revealGate();
    authState.view = "blocked";
    authState.viewError = "";
    renderGateView("blocked");
  }

  async function recheckSessionAndRoute() {
    clearPendingPoll();
    showLoading();
    let s;
    try {
      s = await fetchSession();
    } catch (err) {
      showSessionError(err);
      return;
    }
    authState.session = s;
    if (isActiveShape(s)) {
      hardReload();
      return;
    }
    if (isPendingShape(s)) {
      showPending(s);
      return;
    }
    if (s.authenticated) {
      showBlocked(s);
      return;
    }
    showGate({ view: defaultGateView(s), session: s });
  }

  /**
   * Called by app.js at boot. Resolves with {status:"authenticated", session}
   * only when an active session exists. Otherwise renders the gate / pending /
   * blocked view and returns a never-resolving promise (next transition reloads
   * the page).
   */
  async function ensureAuthenticated() {
    showLoading();
    let s;
    try {
      s = await fetchSession();
    } catch (err) {
      showSessionError(err);
      return new Promise(() => {});
    }
    authState.session = s;
    authState.localAutoLogin = !!s.local_auto_login;
    authState.localAutoLoginSuppressed = !!s.local_auto_login_suppressed;
    authState.isSandbox = !!s.is_sandbox;
    if (isActiveShape(s)) {
      hideGate();
      return { status: "authenticated", session: s };
    }
    if (isPendingShape(s)) {
      showPending(s);
      return new Promise(() => {});
    }
    if (s.authenticated) {
      showBlocked(s);
      return new Promise(() => {});
    }
    showGate({ view: defaultGateView(s), session: s });
    return new Promise(() => {});
  }

  /** Called by app.js when a business API returned 401 AUTH_REQUIRED. */
  async function handleUnauthorized() {
    clearPendingPoll();
    stopLoginLockTimer();
    let s = null;
    try {
      s = await fetchSession();
    } catch {}
    if (s) authState.session = s;
    if (s && isActiveShape(s)) {
      if (!tryReload()) {
        showGate({ view: "landing", session: s });
        showAuthToast("登录状态校验失败，请重新登录", 3600);
      }
      return;
    }
    if (s && isPendingShape(s)) {
      showPending(s);
      return;
    }
    if (s && s.authenticated) {
      showBlocked(s);
      return;
    }
    showGate({ view: "landing", session: s || authState.session || fallbackSession() });
    showAuthToast("登录状态已过期，请重新登录", 3600);
  }

  async function logout() {
    clearPendingPoll();
    teardownGuest();
    let requestError = null;
    try {
      await requestJson("/api/auth/logout", { method: "POST", body: {} });
    } catch (err) {
      if (err.status !== 401) requestError = err;
    }
    if (requestError) throw requestError;

    authState.session = null;
    authState.guestAvailable = null;
    authState.guestChecked = false;
    authState.guestNotice = null;
    authState.guestStarting = false;
    authState.loginGesture = null;
    authState.pad = null;
    authState.viewError = "";
    authState.busy = false;
    authState.loginLockUntil = 0;
    stopLoginLockTimer();
    authState.adminChallenge = null;
    authState.signup = freshSignupState();
    authState.signup.invite = getInviteParam();
    authState.forgot = freshForgotState();
    authState.loginIdentifier = getLastIdentifier();
    authState.rememberEmail = true;
    authState.forgot.email = getLastIdentifier();
    // After an explicit logout the server marks the sandbox opt-out cookie;
    // keep the local-only "进入本地沙盒" entry visible on the landing view.
    const afterLogout = normalizeSession({
      authenticated: false,
      trial: fallbackTrial(),
      local_auto_login: authState.localAutoLogin,
      local_auto_login_suppressed: authState.localAutoLogin,
    });
    authState.isSandbox = false;
    showGate({ view: "landing", session: afterLogout });
    return true;
  }

  /* ------------------------------------------------------------------------
     Gate rendering: shell, brand, seat meter, tabs
     ------------------------------------------------------------------------ */

  function topbarHtml(backOpts) {
    const back =
      backOpts && backOpts.goto
        ? `<button class="auth-back-btn" type="button" data-goto="${esc(backOpts.goto)}">${ic("arrowLeft", 15)}<span>${esc(backOpts.label || "返回")}</span></button>`
        : "";
    return `
      <header class="auth-topbar">
        <div class="auth-brand">
          <div class="auth-brand-mark" aria-hidden="true">${ic("brandWave", 18)}</div>
          <span class="auth-brand-name">即席 iTALK</span>
        </div>
        ${back}
      </header>`;
  }

  function errorRegionHtml() {
    return `<div id="auth-view-error" class="auth-error hidden" role="alert"></div>`;
  }

  function gestureStepsHtml() {
    return `
      <div class="gesture-steps" data-gesture-steps aria-hidden="true">
        <span class="gesture-step is-active" data-step="1"><i>1</i> 绘制手势</span>
        <span class="gesture-step" data-step="2"><i>2</i> 再画一次确认</span>
      </div>`;
  }

  /* ------------------------------------------------------------------------
     Gate rendering: individual views
     ------------------------------------------------------------------------ */

  function landingViewHtml() {
    const paused = !!authState.landingMotionPaused;
    const session = currentSession();
    return `
      <section class="auth-view auth-landing" aria-label="即席 iTALK">
        <div class="auth-landing-brand">
          <div class="auth-brand-mark auth-brand-mark-lg" aria-hidden="true">${ic("brandWave", 28)}</div>
          <h1 class="auth-landing-name">即席 iTALK</h1>
          <p class="auth-landing-sub">每天 3 分钟 · 即兴表达健身房</p>
        </div>
        <div class="auth-landing-stage">
          <div class="landing-resonance${paused ? " is-paused" : ""}">
            <svg class="landing-resonance-svg" viewBox="0 0 220 220" aria-hidden="true" focusable="false">
              <circle class="landing-glow" cx="110" cy="110" r="68"></circle>
              <circle class="landing-orbit" cx="110" cy="110" r="96"></circle>
              <circle class="landing-ring ring-1" cx="110" cy="110" r="64"></circle>
              <circle class="landing-ring ring-2" cx="110" cy="110" r="64"></circle>
            </svg>
            <div class="landing-wave" aria-hidden="true">
              <span class="landing-bar"></span>
              <span class="landing-bar"></span>
              <span class="landing-bar"></span>
              <span class="landing-bar"></span>
              <span class="landing-bar"></span>
              <span class="landing-bar"></span>
              <span class="landing-bar"></span>
            </div>
          </div>
          <button
            class="landing-motion-toggle"
            type="button"
            data-motion-toggle
            aria-label="${paused ? "播放动效" : "暂停动效"}"
          >${ic(paused ? "play" : "pause", 13)}</button>
        </div>
        <div class="auth-landing-actions">
          ${localSandboxEntryHtml(session)}
          <button class="btn-primary auth-landing-btn" type="button" data-goto="login">登录</button>
          <button class="btn-secondary auth-landing-btn" type="button" data-goto="signup">注册</button>
          <button class="auth-landing-guest-btn" type="button" data-guest-start ${authState.guestStarting ? "disabled" : ""}><span>游客试玩</span>${ic("arrowRight", 15)}</button>
          <p id="auth-landing-note" class="auth-landing-note${authState.guestNotice ? "" : " hidden"}" role="status" aria-live="polite">${authState.guestNotice ? esc(authState.guestNotice) : ""}</p>
        </div>
      </section>`;
  }

  function localSandboxEntryHtml(session) {
    const s = session || currentSession();
    if (!s.local_auto_login) return "";
    return `
          <button class="btn-primary auth-landing-btn auth-landing-sandbox-btn" type="button" data-local-auto-login ${authState.autoLoginBusy ? "disabled" : ""}><span>进入本地沙盒</span>${ic("arrowRight", 15)}</button>
          <p class="auth-landing-hint">测试模式 · 免登录直接进入主界面（仅本地 SQLite 沙盒）</p>`;
  }

  function loginViewHtml() {
    const identifier = authState.loginIdentifier || getLastIdentifier();
    const remember = authState.rememberEmail !== false;
    return `
      <section class="auth-view" aria-label="登录">
        <div class="auth-heading">
          <h1 class="auth-title">登录</h1>
          <p class="auth-sub">输入邮箱并绘制手势即可登录</p>
        </div>
        <div class="auth-form">
          <label class="auth-field" for="login-identifier">
            <span class="auth-label">邮箱</span>
            <input
              id="login-identifier"
              name="identifier"
              class="text-input auth-input"
              type="text"
              inputmode="email"
              autocomplete="username"
              autocapitalize="none"
              autocorrect="off"
              spellcheck="false"
              enterkeyhint="done"
              placeholder="you@example.com"
              value="${esc(identifier)}"
            />
          </label>
          <div class="auth-utility-row">
            <label class="auth-remember" for="login-remember">
              <input id="login-remember" type="checkbox" ${remember ? "checked" : ""} />
              <span>记住邮箱</span>
            </label>
            <button type="button" class="auth-text-link" data-goto="forgot">忘记手势？</button>
          </div>
          <hr class="auth-divider" />
          <div class="gesture-block">
            <div class="auth-label-row">
              <span class="auth-label">手势</span>
              <span class="auth-hint">至少 4 个点，画完即验证</span>
            </div>
            <div data-gesture-host="login"></div>
          </div>
          ${errorRegionHtml()}
        </div>
        <p class="auth-switch-row">还没有账号？<button type="button" class="auth-text-link" data-goto="signup">去注册</button></p>
      </section>`;
  }

  function signupClosedNoticeHtml(session) {
    const reason = signupClosedReason(session);
    if (!reason) return "";
    const t = (session || currentSession()).trial || fallbackTrial();
    const text = Number(t.seats_remaining) <= 0 ? "本轮名额已满，暂无法注册。" : "本轮暂未开放报名，请稍后再试。";
    return `
      <div class="auth-notice is-warn" role="status">
        <div class="auth-notice-row">${ic("alertTriangle", 16)}<span>${esc(text)}</span></div>
      </div>`;
  }

  function signupViewHtml(session) {
    const s = session || currentSession();
    const store = authState.signup;
    const closed = !isSignupOpen(s);
    const invite = store.invite || getInviteParam();
    const codeLeft = Math.max(0, Math.ceil(((store.cooldownUntil || 0) - Date.now()) / 1000));
    const sendLabel = store.codeSent ? "重新发送" : "发送验证码";
    const sendDisabled = closed || codeLeft > 0;
    const disabledAttr = closed ? "disabled" : "";
    const devHidden = !(store.codeSent && store.devCode);
    const codeStatus = store.codeSent ? (store.devCode ? "" : "验证码已发送，请查收邮箱") : "";
    return `
      <section class="auth-view" aria-label="注册">
        <div class="auth-heading">
          <h1 class="auth-title">注册</h1>
          <p class="auth-sub">填写邀请码与邮箱，设置 9 宫格登录手势</p>
        </div>
        ${signupClosedNoticeHtml(s)}
        <form id="signup-form" class="auth-form" novalidate>
          <label class="auth-field" for="signup-invite">
            <span class="auth-label">邀请码</span>
            <input
              id="signup-invite"
              name="invite_code"
              class="text-input auth-input"
              type="text"
              autocomplete="off"
              autocapitalize="none"
              autocorrect="off"
              spellcheck="false"
              enterkeyhint="next"
              placeholder="ITALK-XXXXXX"
              value="${esc(invite)}"
              ${disabledAttr}
              aria-describedby="signup-invite-hint"
            />
            <span id="signup-invite-hint" class="auth-hint">区分大小写，建议直接粘贴</span>
          </label>
          <label class="auth-field" for="signup-email">
            <span class="auth-label">邮箱</span>
            <input
              id="signup-email"
              name="email"
              class="text-input auth-input"
              type="email"
              inputmode="email"
              autocomplete="email"
              autocapitalize="none"
              autocorrect="off"
              spellcheck="false"
              enterkeyhint="next"
              placeholder="you@example.com"
              value="${esc(store.email)}"
              ${disabledAttr}
            />
          </label>
          <div class="auth-field">
            <label class="auth-label" for="signup-code">邮箱验证码</label>
            <div class="auth-code-row">
              <input
                id="signup-code"
                name="code"
                class="text-input auth-input auth-otp"
                type="text"
                inputmode="numeric"
                pattern="[0-9]*"
                maxlength="6"
                autocomplete="one-time-code"
                enterkeyhint="done"
                placeholder="6 位数字"
                value="${esc(store.code)}"
                ${disabledAttr}
              />
              <button
                id="btn-signup-send"
                class="auth-code-btn"
                type="button"
                data-cooldown-kind="signup"
                data-cooldown-label="${esc(sendLabel)}"
                ${sendDisabled ? "disabled" : ""}
                ${closed ? 'data-cooldown-blocked="1"' : ""}
              >${codeLeft > 0 ? `重新发送 (${codeLeft}s)` : sendLabel}</button>
            </div>
            <div id="signup-code-status" class="auth-hint" role="status" aria-live="polite">${esc(codeStatus)}</div>
            <div id="signup-devcode" class="auth-dev-code ${devHidden ? "hidden" : ""}" role="status">
              ${devHidden ? "" : `开发模式验证码：<strong>${esc(store.devCode)}</strong>`}
            </div>
          </div>
          <hr class="auth-divider" />
          <div class="gesture-block">
            <div class="auth-label-row">
              <span class="auth-label">设置手势</span>
              <span class="auth-hint">至少 4 点，画两次</span>
            </div>
            ${gestureStepsHtml()}
            <div data-gesture-host="signup"></div>
          </div>
          ${errorRegionHtml()}
          <button id="signup-submit" class="btn-primary auth-submit" type="submit" ${closed ? "disabled" : ""}>注册</button>
        </form>
        <p class="auth-switch-row">已有账号？<button type="button" class="auth-text-link" data-goto="login">去登录</button></p>
      </section>`;
  }

  function forgotViewHtml() {
    const store = authState.forgot;
    const codeLeft = Math.max(0, Math.ceil(((store.cooldownUntil || 0) - Date.now()) / 1000));
    const sendLabel = store.codeSent ? "重新发送" : "发送验证码";
    const sendDisabled = codeLeft > 0;
    const devHidden = !(store.codeSent && store.devCode);
    const codeStatus = store.codeSent ? (store.devCode ? "" : "验证码已发送，请查收邮箱") : "";
    return `
      <section class="auth-view" aria-label="找回手势">
        <div class="auth-heading">
          <h1 class="auth-title">找回手势</h1>
          <p class="auth-sub">验证邮箱后重新绘制两次新手势</p>
        </div>
        <form id="forgot-form" class="auth-form" novalidate>
          <label class="auth-field" for="forgot-email">
            <span class="auth-label">邮箱</span>
            <input
              id="forgot-email"
              name="email"
              class="text-input auth-input"
              type="email"
              inputmode="email"
              autocomplete="email"
              autocapitalize="none"
              autocorrect="off"
              spellcheck="false"
              enterkeyhint="next"
              placeholder="you@example.com"
              value="${esc(store.email)}"
            />
          </label>
          <div class="auth-field">
            <label class="auth-label" for="forgot-code">邮箱验证码</label>
            <div class="auth-code-row">
              <input
                id="forgot-code"
                name="code"
                class="text-input auth-input auth-otp"
                type="text"
                inputmode="numeric"
                pattern="[0-9]*"
                maxlength="6"
                autocomplete="one-time-code"
                enterkeyhint="done"
                placeholder="6 位数字"
                value="${esc(store.code)}"
              />
              <button
                id="btn-forgot-send"
                class="auth-code-btn"
                type="button"
                data-cooldown-kind="forgot"
                data-cooldown-label="${esc(sendLabel)}"
                ${sendDisabled ? "disabled" : ""}
              >${codeLeft > 0 ? `重新发送 (${codeLeft}s)` : sendLabel}</button>
            </div>
            <div id="forgot-code-status" class="auth-hint" role="status" aria-live="polite">${esc(codeStatus)}</div>
            <div id="forgot-devcode" class="auth-dev-code ${devHidden ? "hidden" : ""}" role="status">
              ${devHidden ? "" : `开发模式验证码：<strong>${esc(store.devCode)}</strong>`}
            </div>
          </div>
          <hr class="auth-divider" />
          <div class="gesture-block">
            <div class="auth-label-row">
              <span class="auth-label">设置新手势</span>
              <span class="auth-hint">至少 4 点，画两次</span>
            </div>
            ${gestureStepsHtml()}
            <div data-gesture-host="forgot"></div>
          </div>
          ${errorRegionHtml()}
          <button id="forgot-submit" class="btn-primary auth-submit" type="submit">重置手势并登录</button>
        </form>
      </section>`;
  }

  function adminTokenViewHtml() {
    const ch = authState.adminChallenge;
    const valid = !!(ch && ch.challenge);
    return `
      <section class="auth-view" aria-label="管理员验证">
        <div class="auth-heading">
          <h1 class="auth-title">管理员验证</h1>
          <p class="auth-sub">请输入管理员令牌完成二步验证</p>
        </div>
        ${
          valid
            ? `<form id="admin-token-form" class="auth-form" novalidate>
                <div class="auth-field">
                  <label class="auth-label" for="admin-token-input">管理员令牌</label>
                  <div class="auth-password-wrap">
                    <input
                      id="admin-token-input"
                      name="token"
                      class="text-input auth-input auth-token-input"
                      type="password"
                      autocomplete="off"
                      autocapitalize="none"
                      autocorrect="off"
                      spellcheck="false"
                      enterkeyhint="done"
                      placeholder="请输入管理员令牌"
                    />
                    <button
                      id="btn-toggle-admin-token"
                      class="auth-eye-btn"
                      type="button"
                      aria-pressed="false"
                      aria-label="显示令牌"
                    >${ic("eye", 18)}</button>
                  </div>
                </div>
                ${errorRegionHtml()}
                <button id="admin-token-submit" class="btn-primary auth-submit" type="submit">验证</button>
              </form>`
            : `<div class="auth-notice is-warn" role="alert">
                <div class="auth-notice-row">${ic("alertTriangle", 16)}<span>验证已失效，请重新登录。</span></div>
              </div>`
        }
      </section>`;
  }

  function pendingViewHtml(session) {
    const s = session || currentSession();
    const acc = s.account || {};
    const email = acc.email || acc.username || "你的账号";
    return `
      <section class="auth-status-view" aria-label="名额审核中">
        <span class="auth-status-icon" aria-hidden="true">${ic("clock", 30)}</span>
        <h1 class="auth-title">名额审核中</h1>
        <p class="auth-lead">管理员确认后即可开始练习。</p>
        <span class="auth-account-pill">${ic("mail", 15)}<span>${esc(email)}</span></span>
        <p class="auth-status-note" id="pending-hint" role="status" aria-live="polite">正在等待管理员确认…</p>
        <div class="auth-actions">
          <button id="btn-pending-refresh" class="btn-primary" type="button">${ic("refresh", 17)} 刷新状态</button>
          <button id="btn-pending-logout" class="btn-ghost" type="button">${ic("logout", 17)} 退出登录</button>
        </div>
      </section>`;
  }

  function blockedViewHtml(session) {
    const s = session || currentSession();
    const acc = s.account || {};
    const status = acc.status || "";
    const disabled = status === "disabled";
    const email = acc.email || acc.username || "当前账号";
    return `
      <section class="auth-status-view" aria-label="账号暂不可用">
        <span class="auth-status-icon is-danger" aria-hidden="true">${ic("lock", 30)}</span>
        <h1 class="auth-title">${disabled ? "账号已停用" : "账号暂不可用"}</h1>
        <p class="auth-lead">${disabled ? "账号已停用，请联系管理员。" : "账号暂不可用，请刷新状态或联系管理员。"}</p>
        <span class="auth-account-pill">${ic("user", 15)}<span>${esc(email)}</span></span>
        <div class="auth-actions">
          <button id="btn-blocked-refresh" class="btn-primary" type="button">${ic("refresh", 17)} 刷新状态</button>
          <button id="btn-blocked-logout" class="btn-ghost" type="button">${ic("logout", 17)} 退出登录</button>
        </div>
      </section>`;
  }

  function errorViewHtml() {
    return `
      <section class="auth-status-view" id="auth-view-panel" aria-label="无法连接服务">
        <span class="auth-status-icon is-danger" aria-hidden="true">${ic("alertTriangle", 30)}</span>
        <h1 class="auth-title">暂时无法连接服务</h1>
        <p class="auth-lead">请确认本地 iTALK 服务已启动，然后点击下方按钮重试。</p>
        <p class="auth-status-note">${esc(authState.bootError || "网络连接失败")}</p>
        <div class="auth-actions">
          <button class="btn-primary" type="button" data-auth-retry-boot>${ic("refresh", 17)} 重新连接</button>
        </div>
      </section>`;
  }

  /* ------------------------------------------------------------------------
     Landing → guest start (one-line note only, never an extra CTA button)
     ------------------------------------------------------------------------ */

  function isGuestKnownUnavailable() {
    const t = authState.session && authState.session.trial ? authState.session.trial : null;
    return authState.guestAvailable === false || (t && t.guest_available === false);
  }

  function setLandingGuestNote(text) {
    authState.guestNotice = text ? String(text) : null;
    const note = document.getElementById("auth-landing-note");
    if (note) {
      note.textContent = authState.guestNotice || "";
      note.classList.toggle("hidden", !authState.guestNotice);
    }
  }

  function setLandingGuestBusy(busy) {
    authState.guestStarting = !!busy;
    const btn = document.querySelector(".auth-landing [data-guest-start]");
    if (btn) {
      btn.disabled = !!busy;
      btn.setAttribute("aria-busy", busy ? "true" : "false");
    }
  }

  async function fetchGuestAvailability(force = false) {
    if (authState.guestFetching) return;
    if (!force && authState.guestChecked) return;
    authState.guestFetching = true;
    try {
      const res = await requestJson("/api/guest/status");
      const available =
        res && typeof res.available === "boolean"
          ? res.available
          : res && res.trial && res.trial.guest_available !== undefined
            ? !!res.trial.guest_available
            : null;
      if (available !== null) {
        authState.guestAvailable = available;
        authState.guestChecked = true;
        if (res.trial && authState.session) {
          authState.session.trial = normalizeTrial(res.trial, authState.session.trial);
        }
      }
    } catch {
      // Unknown availability: leave the button enabled; POST /api/guest/start stays authoritative.
    } finally {
      authState.guestFetching = false;
    }
  }

  async function startGuestTrial() {
    if (authState.guestStarting || guest.active) return;
    if (isGuestKnownUnavailable()) {
      setLandingGuestNote("本次游客试玩已使用，注册或登录后继续练习。");
      return;
    }
    setLandingGuestNote("");
    setLandingGuestBusy(true);
    try {
      const res = await requestJson("/api/guest/start", { method: "POST", body: {} });
      authState.guestStarting = false;
      // The trial is consumed on success; keep local truth aligned with server.
      authState.guestAvailable = false;
      authState.guestChecked = true;
      if (authState.session) authState.session.trial.guest_available = false;
      openGuestView(res);
    } catch (err) {
      setLandingGuestBusy(false);
      if (err.status === 409) {
        authState.guestAvailable = false;
        authState.guestChecked = true;
        if (authState.session) authState.session.trial.guest_available = false;
        const used =
          err.code === "GUEST_USED" ||
          err.code === "DEVICE_USED" ||
          /已使用|已体验|领过|试玩过/.test(err.message || "");
        setLandingGuestNote(used ? "本次游客试玩已使用，注册或登录后继续练习。" : errorMessage(err));
      } else {
        setLandingGuestNote(errorMessage(err) || "游客试玩暂时不可用，请稍后再试。");
      }
    }
  }

  /* ------------------------------------------------------------------------
     Gate rendering dispatcher + navigation
     ------------------------------------------------------------------------ */

  function renderGateView(view) {
    if (!els.gateInner) return;
    stopLoginLockTimer();
    const views = ["landing", "login", "signup", "forgot", "admin-token", "pending", "blocked", "error"];
    const current = views.includes(view) ? view : "landing";
    authState.view = current;
    if (current === "landing") {
      els.gateInner.innerHTML = `<div class="auth-card auth-card-landing" data-auth-view="landing">${landingViewHtml()}</div>`;
    } else {
      let body = "";
      let backOpts = null;
      if (current === "login") {
        body = loginViewHtml();
        backOpts = { label: "返回", goto: "landing" };
      } else if (current === "signup") {
        body = signupViewHtml(currentSession());
        backOpts = { label: "返回", goto: "landing" };
      } else if (current === "forgot") {
        body = forgotViewHtml();
        backOpts = { label: "返回", goto: "login" };
      } else if (current === "admin-token") {
        body = adminTokenViewHtml();
        backOpts = { label: "返回登录", goto: "login" };
      } else if (current === "pending") {
        body = pendingViewHtml(currentSession());
      } else if (current === "blocked") {
        body = blockedViewHtml(currentSession());
      } else {
        body = errorViewHtml();
      }
      els.gateInner.innerHTML = `
        <div class="auth-card" data-auth-view="${esc(current)}">
          ${topbarHtml(backOpts)}
          <div class="auth-card-body">${body}</div>
        </div>`;
    }
    try {
      els.gate.scrollTop = 0;
    } catch {}

    bindGateView(current);
    if (authState.viewError) {
      applyViewError(authState.viewError);
    }
    if (current === "pending") {
      startPendingPoll();
    } else {
      clearPendingPoll();
    }
    ensureCooldownTicker();
    tickCooldowns();
  }

  function showGate(opts = {}) {
    if (!els.gate) return;
    clearPendingPoll();
    stopLoginLockTimer();
    if (guest.active) teardownGuest();
    revealGate();
    if (opts.session !== undefined) authState.session = opts.session;
    const view = opts.view || "landing";
    authState.view = view;
    if (opts.error !== undefined) authState.viewError = opts.error;
    else if (!opts.keepError) authState.viewError = "";
    if (view === "loading") {
      showLoading();
      return;
    }
    renderGateView(view);
    fetchGuestAvailability(false);
  }

  /* ------------------------------------------------------------------------
     Local sandbox auto-login (ITALK_LOCAL_AUTO_LOGIN=1, local SQLite only)
     - The server resolves the sandbox account automatically; this helper only
       re-enters after an explicit logout ("进入本地沙盒" on the landing view).
     - Never shown when the server says the feature is off or production.
     ------------------------------------------------------------------------ */

  function canAutoLogin() {
    return !!(authState.localAutoLogin && !authState.isSandbox);
  }

  function sandboxAutoLoginAvailable(session) {
    const s = session || authState.session;
    return !!(s && s.local_auto_login && !s.local_auto_login_suppressed);
  }

  async function enterLocalSandbox() {
    if (authState.autoLoginBusy) return;
    authState.autoLoginBusy = true;
    try {
      await requestJson("/api/auth/local-auto-login", { method: "POST", body: {} });
      hardReload();
    } catch (err) {
      authState.autoLoginBusy = false;
      showAuthToast(errorMessage(err), 3600);
    }
  }

  function handleGoto(target) {
    if (authState.busy || authState.guestStarting) return;
    if (!target || target === "landing") {
      authState.viewError = "";
      authState.busy = false;
      authState.loginGesture = null;
      authState.adminChallenge = null;
      authState.guestNotice = null;
      showGate({ view: "landing" });
      return;
    }
    if (target === "login") {
      authState.viewError = "";
      authState.busy = false;
      authState.loginGesture = null;
      authState.adminChallenge = null;
      authState.guestNotice = null;
      showGate({ view: "login" });
      return;
    }
    if (target === "signup") {
      if (!authState.signup.invite) authState.signup.invite = getInviteParam();
      authState.viewError = "";
      authState.busy = false;
      authState.signup.first = null;
      authState.signup.second = null;
      authState.pad = null;
      authState.adminChallenge = null;
      authState.guestNotice = null;
      showGate({ view: "signup" });
      return;
    }
    if (target === "forgot") {
      const typed = String(authState.loginIdentifier || "").trim();
      if (isValidEmail(typed)) authState.forgot.email = typed;
      else if (!authState.forgot.email) authState.forgot.email = getLastIdentifier();
      authState.viewError = "";
      authState.busy = false;
      authState.forgot.first = null;
      authState.forgot.second = null;
      authState.pad = null;
      authState.adminChallenge = null;
      authState.guestNotice = null;
      showGate({ view: "forgot" });
    }
  }

  /* ------------------------------------------------------------------------
     Gesture pad component (3×3, pointer + keyboard, Android midpoint rule)
     ------------------------------------------------------------------------ */

  const GESTURE_DOT_POS = {
    1: { x: 16.6667, y: 16.6667 },
    2: { x: 50, y: 16.6667 },
    3: { x: 83.3333, y: 16.6667 },
    4: { x: 16.6667, y: 50 },
    5: { x: 50, y: 50 },
    6: { x: 83.3333, y: 50 },
    7: { x: 16.6667, y: 83.3333 },
    8: { x: 50, y: 83.3333 },
    9: { x: 83.3333, y: 83.3333 },
  };

  function gestureMidpoint(a, b) {
    if (!a || !b || a === b) return null;
    const r1 = Math.floor((a - 1) / 3);
    const c1 = (a - 1) % 3;
    const r2 = Math.floor((b - 1) / 3);
    const c2 = (b - 1) % 3;
    const dr = r2 - r1;
    const dc = c2 - c1;
    if (dr % 2 !== 0 || dc % 2 !== 0) return null;
    const mid = (r1 + dr / 2) * 3 + (c1 + dc / 2) + 1;
    return mid !== a && mid !== b ? mid : null;
  }

  /** Pure helper: append a dot applying the standard Android midpoint rule. */
  function appendGestureDot(points, dot) {
    if (!Array.isArray(points)) points = [];
    if (dot < 1 || dot > 9) return points;
    if (points.length >= 9) return points;
    if (points.length && points[points.length - 1] === dot) return points;
    if (points.includes(dot)) return points;
    const last = points.length ? points[points.length - 1] : null;
    const mid = last ? gestureMidpoint(last, dot) : null;
    if (mid && !points.includes(mid)) {
      if (points.length >= 8) {
        points.push(mid);
        return points;
      }
      points.push(mid);
    }
    points.push(dot);
    return points;
  }

  function createGesturePad(host, options = {}) {
    if (!host) return null;
    const opts = options || {};
    host.innerHTML = `
      <div class="gesture-pad" tabindex="0" role="group" aria-label="${esc(
        opts.label || "九宫格手势盘：连接至少 4 个点，也可用键盘 1 到 9 选点、Enter 完成"
      )}" data-gesture-pad>
        <svg class="gesture-lines" viewBox="0 0 300 300" aria-hidden="true" focusable="false">
          <polyline class="gesture-polyline" points=""></polyline>
          <line class="gesture-rubber" x1="0" y1="0" x2="0" y2="0"></line>
        </svg>
        ${Object.keys(GESTURE_DOT_POS)
          .map((n) => {
            const pos = GESTURE_DOT_POS[n];
            return `<button type="button" class="gesture-dot" data-dot="${n}" aria-label="手势点 ${n}" style="left:${pos.x}%;top:${pos.y}%;">${n}</button>`;
          })
          .join("")}
      </div>
      <div class="gesture-meta">
        <span class="gesture-status" data-gesture-status aria-live="polite">连接至少 4 个点，松开结束</span>
        <button type="button" class="gesture-redo" data-gesture-redo>重画</button>
      </div>
      <p class="gesture-key-hint">键盘：Tab 聚焦后按 1–9 选点，Backspace 撤销，Enter 完成</p>`;

    const padEl = host.querySelector("[data-gesture-pad]");
    const polyEl = host.querySelector(".gesture-polyline");
    const rubberEl = host.querySelector(".gesture-rubber");
    const statusEl = host.querySelector("[data-gesture-status]");
    const redoEl = host.querySelector("[data-gesture-redo]");
    if (!padEl) return null;

    const DEFAULT_STATUS = "连接至少 4 个点，松开结束";
    let points = [];
    let locked = false;
    let externalDisabled = false;
    let drawing = false;
    let pointerId = null;
    let lastPointerDownAt = 0;

    function isInactive() {
      return locked || externalDisabled;
    }

    function updatePadState() {
      padEl.classList.toggle("is-locked", locked);
      padEl.classList.toggle("is-disabled", externalDisabled);
      padEl.setAttribute("tabindex", isInactive() ? "-1" : "0");
      if (isInactive()) padEl.setAttribute("aria-disabled", "true");
      else padEl.removeAttribute("aria-disabled");
    }

    function setStatus(text, tone = "") {
      if (!statusEl) return;
      statusEl.textContent = String(text || "");
      if (tone) statusEl.dataset.tone = tone;
      else statusEl.removeAttribute("data-tone");
    }

    function statusForCount() {
      if (!points.length) setStatus(DEFAULT_STATUS);
      else if (points.length < MIN_GESTURE_POINTS) setStatus(`已连接 ${points.length} 个点，至少需要 ${MIN_GESTURE_POINTS} 个点`);
      else setStatus(`已连接 ${points.length} 个点`);
    }

    function dotCenter(dot) {
      const pos = GESTURE_DOT_POS[dot] || { x: 50, y: 50 };
      return { x: pos.x / 100, y: pos.y / 100 };
    }

    function updateVisuals(rubberFraction) {
      padEl.querySelectorAll(".gesture-dot").forEach((dotEl) => {
        const n = Number(dotEl.dataset.dot);
        dotEl.classList.toggle("is-selected", points.includes(n));
      });
      polyEl.setAttribute(
        "points",
        points
          .map((n) => {
            const c = dotCenter(n);
            return `${(c.x * 300).toFixed(1)},${(c.y * 300).toFixed(1)}`;
          })
          .join(" ")
      );
      if (drawing && points.length && rubberFraction) {
        const c = dotCenter(points[points.length - 1]);
        rubberEl.setAttribute("x1", (c.x * 300).toFixed(1));
        rubberEl.setAttribute("y1", (c.y * 300).toFixed(1));
        rubberEl.setAttribute("x2", (Math.max(0, Math.min(1, rubberFraction.x)) * 300).toFixed(1));
        rubberEl.setAttribute("y2", (Math.max(0, Math.min(1, rubberFraction.y)) * 300).toFixed(1));
        rubberEl.style.display = "";
      } else {
        rubberEl.style.display = "none";
      }
    }

    function fractionFromEvent(e) {
      const rect = padEl.getBoundingClientRect();
      if (!rect.width || !rect.height) return { x: 0.5, y: 0.5 };
      return { x: (e.clientX - rect.left) / rect.width, y: (e.clientY - rect.top) / rect.height };
    }

    function hitTest(e) {
      const rect = padEl.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      const fx = (e.clientX - rect.left) / rect.width;
      const fy = (e.clientY - rect.top) / rect.height;
      let best = null;
      let bestDist = Infinity;
      for (let n = 1; n <= 9; n += 1) {
        const c = dotCenter(n);
        const d = Math.hypot(fx - c.x, fy - c.y);
        if (d < bestDist) {
          bestDist = d;
          best = n;
        }
      }
      return bestDist <= 0.19 ? best : null;
    }

    function addDot(dot) {
      if (isInactive()) return false;
      const before = points.length;
      appendGestureDot(points, dot);
      return points.length !== before || (points.length > 0 && points[points.length - 1] === dot);
    }

    function shakePad() {
      padEl.classList.remove("is-shaking");
      // force reflow so the animation can restart
      void padEl.offsetWidth;
      padEl.classList.add("is-shaking");
      setTimeout(() => padEl.classList.remove("is-shaking"), 480);
    }

    function finishPattern() {
      if (isInactive()) return;
      drawing = false;
      pointerId = null;
      const pattern = points.slice();
      updateVisuals(null);
      if (pattern.length < MIN_GESTURE_POINTS) {
        points = [];
        updateVisuals(null);
        setStatus(`至少连接 ${MIN_GESTURE_POINTS} 个点，请重新绘制`, "error");
        shakePad();
        vibrate(60);
        if (typeof opts.onTooShort === "function") opts.onTooShort(pattern);
        return;
      }
      locked = true;
      updatePadState();
      setStatus(`已记录 ${pattern.length} 个点`, "");
      if (typeof opts.onComplete === "function") opts.onComplete(pattern);
    }

    function doReset(emit) {
      points = [];
      locked = false;
      drawing = false;
      pointerId = null;
      updateVisuals(null);
      updatePadState();
      setStatus(DEFAULT_STATUS);
      if (emit && typeof opts.onReset === "function") opts.onReset();
    }

    padEl.addEventListener("pointerdown", (e) => {
      if (isInactive()) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      const dot = hitTest(e);
      if (!dot) return;
      e.preventDefault();
      lastPointerDownAt = Date.now();
      try {
        padEl.setPointerCapture(e.pointerId);
      } catch {}
      drawing = true;
      pointerId = e.pointerId;
      points = [];
      addDot(dot);
      updateVisuals(fractionFromEvent(e));
      statusForCount();
      if (points.length >= 9) {
        finishPattern();
        return;
      }
      if (typeof opts.onStart === "function") opts.onStart();
    });

    padEl.addEventListener("pointermove", (e) => {
      if (!drawing || e.pointerId !== pointerId) return;
      e.preventDefault();
      const dot = hitTest(e);
      if (dot) addDot(dot);
      updateVisuals(fractionFromEvent(e));
      statusForCount();
      if (points.length >= 9) finishPattern();
    });

    function endPointer(e) {
      if (!drawing || e.pointerId !== pointerId) return;
      drawing = false;
      pointerId = null;
      try {
        padEl.releasePointerCapture(e.pointerId);
      } catch {}
      updateVisuals(null);
      finishPattern();
    }
    padEl.addEventListener("pointerup", endPointer);
    padEl.addEventListener("pointercancel", endPointer);

    padEl.addEventListener("keydown", (e) => {
      if (isInactive()) return;
      const key = e.key;
      if (/^[1-9]$/.test(key)) {
        e.preventDefault();
        addDot(Number(key));
        updateVisuals(null);
        statusForCount();
        if (points.length >= 9) finishPattern();
        return;
      }
      if (key === "Backspace") {
        if (!points.length) return;
        e.preventDefault();
        points.pop();
        updateVisuals(null);
        statusForCount();
        return;
      }
      if (key === "Enter" || key === " ") {
        const target = e.target;
        if (target && target.closest && target.closest(".gesture-dot")) return; // native button activation appends that dot
        e.preventDefault();
        if (points.length) finishPattern();
      }
    });

    padEl.addEventListener("click", (e) => {
      const target = e.target;
      const dotEl = target && target.closest ? target.closest(".gesture-dot") : null;
      if (!dotEl) return;
      // Keyboard-generated clicks have detail === 0; pointer input is handled by pointerdown/move/up.
      if (e.detail !== 0) return;
      if (Date.now() - lastPointerDownAt < 700) return;
      if (isInactive()) return;
      addDot(Number(dotEl.dataset.dot));
      updateVisuals(null);
      statusForCount();
      if (points.length >= 9) finishPattern();
    });

    redoEl.addEventListener("click", () => {
      doReset(true);
    });

    updatePadState();

    return {
      el: padEl,
      reset() {
        doReset(false);
      },
      setDisabled(flag) {
        externalDisabled = !!flag;
        updatePadState();
      },
      setStatus(text, tone = "") {
        setStatus(text, tone);
      },
      getPattern() {
        return points.slice();
      },
      focus() {
        if (!isInactive()) padEl.focus({ preventScroll: false });
      },
      shake() {
        shakePad();
      },
      destroy() {
        host.innerHTML = "";
      },
    };
  }

  /* ------------------------------------------------------------------------
     Two-pass gesture confirmation helper
     ------------------------------------------------------------------------ */

  function updateTwoPassSteps(rootEl, store) {
    if (!rootEl) return;
    const steps = rootEl.querySelectorAll("[data-gesture-steps] .gesture-step");
    if (!steps.length) return;
    const first = !!store.first;
    const second = !!store.second;
    steps[0].classList.toggle("is-done", first);
    steps[0].classList.toggle("is-active", !first);
    if (steps[1]) {
      steps[1].classList.toggle("is-done", second);
      steps[1].classList.toggle("is-active", first && !second);
    }
  }

  function resetTwoPass(store, pad, rootEl) {
    store.first = null;
    store.second = null;
    if (pad) {
      pad.reset();
      pad.setDisabled(false);
      pad.setStatus(`请绘制手势（至少连接 ${MIN_GESTURE_POINTS} 个点）`, "");
    }
    updateTwoPassSteps(rootEl, store);
  }

  function handleTwoPassPattern(store, pattern, pad, rootEl) {
    if (!store.first) {
      store.first = pattern;
      if (pad) {
        pad.reset();
        pad.setStatus(`已记录第 1 次手势（${pattern.length} 个点），请再画一次确认`, "");
      }
      updateTwoPassSteps(rootEl, store);
      return;
    }
    if (!store.second) {
      if (patternsEqual(store.first, pattern)) {
        store.second = pattern;
        if (pad) {
          pad.reset();
          pad.setDisabled(true);
          pad.setStatus("两次手势一致，手势已确认。需要修改请点「重画」", "ok");
        }
        updateTwoPassSteps(rootEl, store);
      } else {
        store.first = null;
        store.second = null;
        if (pad) {
          pad.reset();
          pad.setDisabled(false);
          pad.setStatus("两次手势不一致，请从第 1 次重新绘制", "error");
          pad.shake();
        }
        vibrate([60, 40, 60]);
        updateTwoPassSteps(rootEl, store);
      }
    }
  }

  /* ------------------------------------------------------------------------
     View error helpers / busy buttons / cooldowns
     ------------------------------------------------------------------------ */

  function applyViewError(message) {
    const el = document.getElementById("auth-view-error");
    if (!el) return;
    if (!message) {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.innerHTML = `${ic("alertTriangle", 16)}<span>${esc(message)}</span>`;
    el.classList.remove("hidden");
  }

  function setViewError(message) {
    const msg = String(message || "");
    const el = document.getElementById("auth-view-error");
    if (msg && authState.viewError === msg && el && !el.classList.contains("hidden")) return;
    authState.viewError = msg;
    applyViewError(authState.viewError);
  }

  function clearViewError() {
    if (!authState.viewError) {
      const el = document.getElementById("auth-view-error");
      if (el) el.classList.add("hidden");
      return;
    }
    authState.viewError = "";
    applyViewError("");
  }

  function shakeCard() {
    const card = els.gateInner ? els.gateInner.querySelector(".auth-card") : null;
    if (!card) return;
    card.classList.remove("is-shaking");
    void card.offsetWidth;
    card.classList.add("is-shaking");
    setTimeout(() => card.classList.remove("is-shaking"), 500);
  }

  function setBusyButton(btn, busy, label) {
    if (!btn) return;
    btn.disabled = !!busy;
    btn.classList.toggle("is-loading", !!busy);
    btn.setAttribute("aria-busy", busy ? "true" : "false");
    if (label) btn.textContent = label;
  }

  function focusField(id) {
    const el = document.getElementById(id);
    if (el && typeof el.focus === "function") {
      try {
        el.focus();
      } catch {}
    }
  }

  function ensureCooldownTicker() {
    if (authState.cooldownTickId) return;
    authState.cooldownTickId = setInterval(tickCooldowns, 250);
  }

  function tickCooldowns() {
    const buttons = document.querySelectorAll("[data-cooldown-kind]");
    if (!buttons.length) {
      if (authState.cooldownTickId) {
        clearInterval(authState.cooldownTickId);
        authState.cooldownTickId = null;
      }
      return;
    }
    buttons.forEach((btn) => {
      const kind = btn.dataset.cooldownKind;
      const store = kind === "signup" ? authState.signup : authState.forgot;
      const baseLabel = btn.dataset.cooldownLabel || "发送验证码";
      const blocked = btn.dataset.cooldownBlocked === "1";
      const busy = btn.dataset.cooldownBusy === "1";
      const left = Math.max(0, Math.ceil(((store.cooldownUntil || 0) - Date.now()) / 1000));
      if (busy) {
        btn.disabled = true;
        btn.textContent = "发送中…";
        return;
      }
      if (left > 0) {
        btn.disabled = true;
        btn.textContent = `重新发送 (${left}s)`;
        return;
      }
      if (blocked) {
        btn.disabled = true;
        btn.textContent = baseLabel;
        return;
      }
      btn.disabled = false;
      btn.textContent = baseLabel;
    });
  }

  function startCooldown(kind, seconds) {
    const store = kind === "signup" ? authState.signup : authState.forgot;
    const s = Math.max(1, Math.floor(Number(seconds) || 60));
    store.cooldownUntil = Date.now() + s * 1000;
    ensureCooldownTicker();
    tickCooldowns();
  }

  /* ------------------------------------------------------------------------
     Login lock: 2 wrong tries → 429 LOGIN_LOCKED + Retry-After (gesture + token share it)
     ------------------------------------------------------------------------ */

  function stopLoginLockTimer() {
    if (authState.loginLockTimerId) {
      clearInterval(authState.loginLockTimerId);
      authState.loginLockTimerId = null;
    }
  }

  function isLoginLocked() {
    return !!authState.loginLockUntil && authState.loginLockUntil > Date.now();
  }

  function clearLoginLock() {
    authState.loginLockUntil = 0;
    stopLoginLockTimer();
  }

  function normalizeLoginLock() {
    if (authState.loginLockUntil && authState.loginLockUntil <= Date.now()) {
      authState.loginLockUntil = 0;
    }
  }

  function loginLockSecondsLeft() {
    return Math.max(0, Math.ceil(((authState.loginLockUntil || 0) - Date.now()) / 1000));
  }

  function updateLoginLockUI() {
    const view = authState.view;
    if (view !== "login" && view !== "admin-token") return;
    const left = loginLockSecondsLeft();
    const locked = left > 0;
    if (view === "login") {
      const input = document.getElementById("login-identifier");
      const remember = document.getElementById("login-remember");
      if (input) input.disabled = locked;
      if (remember) remember.disabled = locked;
      if (authState.pad) authState.pad.setDisabled(locked);
      if (locked) {
        setViewError(`请 ${left} 秒后再试`);
        const errEl = document.getElementById("auth-view-error");
        if (errEl) errEl.setAttribute("aria-live", "polite"); // countdown ticks should not fire assertive alerts
        return;
      }
      const errEl = document.getElementById("auth-view-error");
      if (errEl) errEl.removeAttribute("aria-live");
      if (errEl && /秒后再试/.test(errEl.textContent || "")) clearViewError();
      return;
    }
    // admin-token view
    const tokenInput = document.getElementById("admin-token-input");
    const submitBtn = document.getElementById("admin-token-submit");
    if (tokenInput) tokenInput.disabled = locked;
    if (submitBtn) submitBtn.disabled = locked;
    if (locked) {
      setViewError(`请 ${left} 秒后再试`);
      const errEl = document.getElementById("auth-view-error");
      if (errEl) errEl.setAttribute("aria-live", "polite");
      return;
    }
    const errEl = document.getElementById("auth-view-error");
    if (errEl) errEl.removeAttribute("aria-live");
    if (errEl && /秒后再试/.test(errEl.textContent || "")) clearViewError();
  }

  function tickLoginLock() {
    if (!isLoginLocked()) {
      authState.loginLockUntil = 0;
      stopLoginLockTimer();
      if (authState.view === "login" && authState.pad) {
        authState.pad.setDisabled(false);
        authState.pad.reset();
        authState.pad.setStatus("请重新绘制手势", "");
      }
      updateLoginLockUI();
      return;
    }
    updateLoginLockUI();
  }

  function startLoginLock(seconds) {
    const s = Math.max(1, Math.floor(Number(seconds) || 60));
    authState.loginLockUntil = Date.now() + s * 1000;
    stopLoginLockTimer();
    authState.loginLockTimerId = setInterval(tickLoginLock, 250);
    updateLoginLockUI();
  }

  function ensureLoginLockTimer() {
    normalizeLoginLock();
    updateLoginLockUI();
    if (isLoginLocked() && !authState.loginLockTimerId) {
      authState.loginLockTimerId = setInterval(tickLoginLock, 250);
    }
  }

  /* ------------------------------------------------------------------------
     Login view — gesture completion auto-submits (no login button / form submit)
     ------------------------------------------------------------------------ */

  function bindLoginView() {
    const input = document.getElementById("login-identifier");
    const remember = document.getElementById("login-remember");
    const host = els.gateInner.querySelector('[data-gesture-host="login"]');
    authState.loginGesture = null;
    authState.busy = false;

    if (input) {
      input.addEventListener("input", () => {
        authState.loginIdentifier = input.value;
        input.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (remember) {
      remember.checked = authState.rememberEmail !== false;
      remember.addEventListener("change", () => {
        authState.rememberEmail = remember.checked;
        if (!remember.checked) clearLastIdentifier();
        clearViewError();
      });
    }

    const pad = createGesturePad(host, {
      onComplete(pattern) {
        authState.loginGesture = pattern;
        clearViewError();
        handleLoginSubmit();
      },
      onTooShort() {
        authState.loginGesture = null;
        clearViewError();
      },
      onReset() {
        authState.loginGesture = null;
        clearViewError();
      },
    });
    authState.pad = pad;
    ensureLoginLockTimer();
  }

  async function handleLoginSubmit() {
    if (authState.busy || isLoginLocked()) return;
    const input = document.getElementById("login-identifier");
    const remember = document.getElementById("login-remember");
    const identifier = (input ? input.value : authState.loginIdentifier || "").trim();
    authState.loginIdentifier = identifier;
    const gesture = authState.loginGesture;
    if (!identifier) {
      authState.loginGesture = null;
      if (input) input.setAttribute("aria-invalid", "true");
      setViewError("请输入邮箱地址");
      if (authState.pad) authState.pad.reset();
      focusField("login-identifier");
      return;
    }
    // Cheap client-side guard so a typo never burns one of the two server-side tries.
    // ADMIN_JZ is matched case-insensitively (silently kept working for local admin login).
    const isAdminIdentifier = identifier.toUpperCase() === "ADMIN_JZ";
    if (!isAdminIdentifier && !isValidEmail(identifier)) {
      authState.loginGesture = null;
      if (input) input.setAttribute("aria-invalid", "true");
      setViewError("请输入正确的邮箱地址");
      if (authState.pad) authState.pad.reset();
      focusField("login-identifier");
      return;
    }
    if (input) input.removeAttribute("aria-invalid");
    if (!gesture || gesture.length < MIN_GESTURE_POINTS) {
      setViewError("请绘制手势");
      if (authState.pad) authState.pad.reset();
      return;
    }
    authState.busy = true;
    clearViewError();
    if (input) input.disabled = true;
    if (remember) remember.disabled = true;
    if (authState.pad) authState.pad.setStatus("正在验证…", "");
    try {
      const res = await requestJson("/api/auth/login", {
        method: "POST",
        body: { identifier, gesture },
      });
      if (res && res.requires_admin_token && res.admin_challenge) {
        // Step 1 accepted for an admin: never store the admin identifier, ask for ADMIN_TOKEN next.
        authState.busy = false;
        authState.loginGesture = null;
        clearLoginLock();
        authState.adminChallenge = {
          challenge: String(res.admin_challenge),
          identifier: res.identifier || "ADMIN_JZ",
        };
        showGate({ view: "admin-token" });
        return;
      }
      // Normal login: remember only an email when the checkbox is on; never ADMIN_JZ.
      const emailLike = identifier.indexOf("@") !== -1;
      const shouldRemember = authState.rememberEmail !== false;
      if (emailLike) {
        if (shouldRemember) saveLastIdentifier(identifier);
        else clearLastIdentifier();
      } else if (!shouldRemember) {
        clearLastIdentifier();
      }
      clearLoginLock();
      hardReload();
    } catch (err) {
      authState.busy = false;
      authState.loginGesture = null;
      if (err.status === 429) {
        // Any 429 from login = locked (2 wrong tries / rate limit). Disable pad & show countdown.
        if (authState.pad) {
          authState.pad.reset();
          authState.pad.setStatus("请稍后再试", "error");
        }
        startLoginLock(retryWaitSeconds(err, 60));
        return;
      }
      if (input) input.disabled = false;
      if (remember) remember.disabled = false;
      setViewError(errorMessage(err));
      if (authState.pad) {
        authState.pad.reset();
        authState.pad.setStatus("手势未通过，请重新绘制", "error");
        if (err.status === 401) authState.pad.shake();
      }
      if (err.status === 401) {
        shakeCard();
        vibrate([60, 40, 60]);
      }
    }
  }

  /* ------------------------------------------------------------------------
     Signup view
     ------------------------------------------------------------------------ */

  function bindSignupView() {
    const store = authState.signup;
    const closed = !isSignupOpen(currentSession());
    store.first = null;
    store.second = null;
    const form = document.getElementById("signup-form");
    const inviteInput = document.getElementById("signup-invite");
    const emailInput = document.getElementById("signup-email");
    const codeInput = document.getElementById("signup-code");
    const sendBtn = document.getElementById("btn-signup-send");
    const host = els.gateInner.querySelector('[data-gesture-host="signup"]');

    if (inviteInput) {
      inviteInput.addEventListener("input", () => {
        store.invite = inviteInput.value;
        inviteInput.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (emailInput) {
      emailInput.addEventListener("input", () => {
        store.email = emailInput.value;
        emailInput.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (codeInput) {
      codeInput.addEventListener("input", () => {
        store.code = codeInput.value.replace(/\D/g, "").slice(0, 6);
        if (codeInput.value !== store.code) codeInput.value = store.code;
        codeInput.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (sendBtn) {
      sendBtn.addEventListener("click", async () => {
        await handleSignupSendCode();
      });
    }

    const pad = createGesturePad(host, {
      onComplete(pattern) {
        handleTwoPassPattern(store, pattern, pad, els.gateInner);
        clearViewError();
      },
      onReset() {
        resetTwoPass(store, pad, els.gateInner);
        clearViewError();
      },
    });
    if (pad) pad.setDisabled(closed);
    authState.pad = pad;
    updateTwoPassSteps(els.gateInner, store);

    if (!form) return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      await handleSignupSubmit();
    });
  }

  async function handleSignupSendCode() {
    const store = authState.signup;
    if (authState.signupSending) return;
    if (!isSignupOpen(currentSession())) {
      setViewError(signupClosedReason(currentSession()) || "本轮暂未开放报名");
      return;
    }
    const inviteEl = document.getElementById("signup-invite");
    const emailEl = document.getElementById("signup-email");
    const invite = (inviteEl ? inviteEl.value : store.invite || "").trim();
    const email = (emailEl ? emailEl.value : store.email || "").trim();
    store.invite = inviteEl ? inviteEl.value : store.invite;
    store.email = emailEl ? emailEl.value : store.email;
    if (!invite) {
      if (inviteEl) inviteEl.setAttribute("aria-invalid", "true");
      setViewError("请填写邀请码");
      focusField("signup-invite");
      return;
    }
    if (!isValidEmail(email)) {
      if (emailEl) emailEl.setAttribute("aria-invalid", "true");
      setViewError("请输入正确的邮箱地址");
      focusField("signup-email");
      return;
    }
    const sendBtn = document.getElementById("btn-signup-send");
    if (sendBtn) {
      sendBtn.dataset.cooldownBusy = "1";
      sendBtn.disabled = true;
      sendBtn.textContent = "发送中…";
    }
    authState.signupSending = true;
    clearViewError();
    try {
      const res = await requestJson("/api/auth/signup/request-code", {
        method: "POST",
        body: { email, invite_code: invite },
      });
      store.email = email;
      store.invite = invite;
      store.codeSent = true;
      store.devCode = res && res.dev_code !== undefined && res.dev_code !== null ? String(res.dev_code) : "";
      const wait = Number(res && res.resend_after_s);
      startCooldown("signup", Number.isFinite(wait) && wait > 0 ? wait : 60);
      updateSignupCodeUI();
      showAuthToast(store.devCode ? "验证码已生成" : "验证码已发送");
      const codeEl = document.getElementById("signup-code");
      if (codeEl && !codeEl.disabled) {
        try {
          codeEl.focus();
        } catch {}
      }
    } catch (err) {
      const msg = errorMessage(err);
      setViewError(msg);
      if (err.status === 429) {
        const wait = Number(err.retryAfter);
        if (Number.isFinite(wait) && wait > 0) startCooldown("signup", wait);
      }
      if (["SEAT_FULL", "SIGNUP_CLOSED", "INVITE_INVALID", "INVITE_EXPIRED"].includes(err.code)) {
        await refreshSessionAndRerender("signup", msg);
      }
    } finally {
      authState.signupSending = false;
      const btnNow = document.getElementById("btn-signup-send");
      if (btnNow) delete btnNow.dataset.cooldownBusy;
      tickCooldowns();
    }
  }

  function updateSignupCodeUI() {
    const store = authState.signup;
    const btn = document.getElementById("btn-signup-send");
    if (btn) btn.dataset.cooldownLabel = store.codeSent ? "重新发送" : "发送验证码";
    const box = document.getElementById("signup-devcode");
    if (box) {
      if (store.codeSent && store.devCode) {
        box.classList.remove("hidden");
        box.innerHTML = `开发模式验证码：<strong>${esc(store.devCode)}</strong>`;
      } else {
        box.classList.add("hidden");
        box.innerHTML = "";
      }
    }
    const status = document.getElementById("signup-code-status");
    if (status) {
      status.textContent = store.codeSent ? (store.devCode ? "" : "验证码已发送，请查收邮箱") : "";
    }
  }

  async function refreshSessionAndRerender(view, errorMsg) {
    await refreshSessionQuietly();
    if (view === "signup") {
      authState.signup.first = null;
      authState.signup.second = null;
    }
    if (view === "forgot") {
      authState.forgot.first = null;
      authState.forgot.second = null;
    }
    authState.viewError = errorMsg || "";
    authState.pad = null;
    renderGateView(view);
  }

  async function handleSignupSubmit() {
    const store = authState.signup;
    if (authState.busy) return;
    const inviteEl = document.getElementById("signup-invite");
    const emailEl = document.getElementById("signup-email");
    const codeEl = document.getElementById("signup-code");
    if (inviteEl) store.invite = inviteEl.value;
    if (emailEl) store.email = emailEl.value;
    if (codeEl) store.code = codeEl.value.replace(/\D/g, "").slice(0, 6);
    const invite = (store.invite || "").trim();
    const email = (store.email || "").trim();
    const code = (store.code || "").trim();

    if (!isSignupOpen(currentSession())) {
      setViewError(signupClosedReason(currentSession()) || "本轮暂未开放报名");
      return;
    }
    if (!invite) {
      if (inviteEl) inviteEl.setAttribute("aria-invalid", "true");
      setViewError("请填写邀请码");
      focusField("signup-invite");
      return;
    }
    if (!isValidEmail(email)) {
      if (emailEl) emailEl.setAttribute("aria-invalid", "true");
      setViewError("请输入正确的邮箱地址");
      focusField("signup-email");
      return;
    }
    if (!/^\d{6}$/.test(code)) {
      if (codeEl) codeEl.setAttribute("aria-invalid", "true");
      setViewError("请输入 6 位验证码");
      focusField("signup-code");
      return;
    }
    if (!store.first) {
      setViewError(`请先绘制手势（至少 ${MIN_GESTURE_POINTS} 个点）`);
      if (authState.pad) authState.pad.focus();
      return;
    }
    if (!store.second) {
      setViewError("请再画一次确认");
      if (authState.pad) authState.pad.focus();
      return;
    }
    if (!patternsEqual(store.first, store.second)) {
      setViewError("两次手势不一致，请重画");
      return;
    }

    const btn = document.getElementById("signup-submit");
    authState.busy = true;
    clearViewError();
    setBusyButton(btn, true, "注册中…");
    try {
      await requestJson("/api/auth/signup/verify", {
        method: "POST",
        body: { email, invite_code: invite, code, gesture: store.second },
      });
      saveLastIdentifier(email);
      hardReload();
    } catch (err) {
      authState.busy = false;
      setBusyButton(btn, false, "注册");
      const msg = errorMessage(err);
      setViewError(msg);
      if (["SEAT_FULL", "SIGNUP_CLOSED", "INVITE_INVALID", "INVITE_EXPIRED"].includes(err.code)) {
        await refreshSessionAndRerender("signup", msg);
      } else if (err.code === "OTP_INVALID" || err.code === "OTP_EXPIRED") {
        focusField("signup-code");
      } else if (err.status === 409 && err.code === "DEVICE_USED") {
        // Detail is already shown; keep gesture confirmation so the user can adjust.
      } else if (!err.status || err.status >= 500) {
        setViewError(`${msg}（已保留填写内容，可直接重试）`);
      }
    }
  }

  /* ------------------------------------------------------------------------
     Forgot-gesture view
     ------------------------------------------------------------------------ */

  function bindForgotView() {
    const store = authState.forgot;
    store.first = null;
    store.second = null;
    const form = document.getElementById("forgot-form");
    const emailInput = document.getElementById("forgot-email");
    const codeInput = document.getElementById("forgot-code");
    const sendBtn = document.getElementById("btn-forgot-send");
    const host = els.gateInner.querySelector('[data-gesture-host="forgot"]');

    if (emailInput) {
      emailInput.addEventListener("input", () => {
        store.email = emailInput.value;
        emailInput.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (codeInput) {
      codeInput.addEventListener("input", () => {
        store.code = codeInput.value.replace(/\D/g, "").slice(0, 6);
        if (codeInput.value !== store.code) codeInput.value = store.code;
        codeInput.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (sendBtn) {
      sendBtn.addEventListener("click", async () => {
        await handleForgotSendCode();
      });
    }

    const pad = createGesturePad(host, {
      onComplete(pattern) {
        handleTwoPassPattern(store, pattern, pad, els.gateInner);
        clearViewError();
      },
      onReset() {
        resetTwoPass(store, pad, els.gateInner);
        clearViewError();
      },
    });
    authState.pad = pad;
    updateTwoPassSteps(els.gateInner, store);

    if (!form) return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      await handleForgotSubmit();
    });
  }

  async function handleForgotSendCode() {
    const store = authState.forgot;
    if (authState.forgotSending) return;
    const emailEl = document.getElementById("forgot-email");
    const email = (emailEl ? emailEl.value : store.email || "").trim();
    store.email = emailEl ? emailEl.value : store.email;
    if (!isValidEmail(email)) {
      if (emailEl) emailEl.setAttribute("aria-invalid", "true");
      setViewError("请输入正确的邮箱地址");
      focusField("forgot-email");
      return;
    }
    const sendBtn = document.getElementById("btn-forgot-send");
    if (sendBtn) {
      sendBtn.dataset.cooldownBusy = "1";
      sendBtn.disabled = true;
      sendBtn.textContent = "发送中…";
    }
    authState.forgotSending = true;
    clearViewError();
    try {
      const res = await requestJson("/api/auth/login/request-code", {
        method: "POST",
        body: { email },
      });
      store.email = email;
      store.codeSent = true;
      store.devCode = res && res.dev_code !== undefined && res.dev_code !== null ? String(res.dev_code) : "";
      const wait = Number(res && res.resend_after_s);
      startCooldown("forgot", Number.isFinite(wait) && wait > 0 ? wait : 60);
      updateForgotCodeUI();
      showAuthToast(store.devCode ? "验证码已生成" : "验证码已发送");
      const codeEl = document.getElementById("forgot-code");
      if (codeEl) {
        try {
          codeEl.focus();
        } catch {}
      }
    } catch (err) {
      const msg = errorMessage(err);
      setViewError(msg);
      if (err.status === 429) {
        const wait = Number(err.retryAfter);
        if (Number.isFinite(wait) && wait > 0) startCooldown("forgot", wait);
      }
    } finally {
      authState.forgotSending = false;
      const btnNow = document.getElementById("btn-forgot-send");
      if (btnNow) delete btnNow.dataset.cooldownBusy;
      tickCooldowns();
    }
  }

  function updateForgotCodeUI() {
    const store = authState.forgot;
    const btn = document.getElementById("btn-forgot-send");
    if (btn) btn.dataset.cooldownLabel = store.codeSent ? "重新发送" : "发送验证码";
    const box = document.getElementById("forgot-devcode");
    if (box) {
      if (store.codeSent && store.devCode) {
        box.classList.remove("hidden");
        box.innerHTML = `开发模式验证码：<strong>${esc(store.devCode)}</strong>`;
      } else {
        box.classList.add("hidden");
        box.innerHTML = "";
      }
    }
    const status = document.getElementById("forgot-code-status");
    if (status) {
      status.textContent = store.codeSent ? (store.devCode ? "" : "验证码已发送，请查收邮箱") : "";
    }
  }

  async function handleForgotSubmit() {
    const store = authState.forgot;
    if (authState.busy) return;
    const emailEl = document.getElementById("forgot-email");
    const codeEl = document.getElementById("forgot-code");
    if (emailEl) store.email = emailEl.value;
    if (codeEl) store.code = codeEl.value.replace(/\D/g, "").slice(0, 6);
    const email = (store.email || "").trim();
    const code = (store.code || "").trim();
    if (!isValidEmail(email)) {
      if (emailEl) emailEl.setAttribute("aria-invalid", "true");
      setViewError("请输入正确的注册邮箱");
      focusField("forgot-email");
      return;
    }
    if (!/^\d{6}$/.test(code)) {
      if (codeEl) codeEl.setAttribute("aria-invalid", "true");
      setViewError("请输入 6 位验证码");
      focusField("forgot-code");
      return;
    }
    if (!store.first) {
      setViewError(`请先绘制新手势（至少 ${MIN_GESTURE_POINTS} 个点）`);
      if (authState.pad) authState.pad.focus();
      return;
    }
    if (!store.second) {
      setViewError("请再画一次确认");
      if (authState.pad) authState.pad.focus();
      return;
    }
    if (!patternsEqual(store.first, store.second)) {
      setViewError("两次手势不一致，请重画");
      return;
    }

    const btn = document.getElementById("forgot-submit");
    authState.busy = true;
    clearViewError();
    setBusyButton(btn, true, "验证中…");
    try {
      await requestJson("/api/auth/login/verify-code", {
        method: "POST",
        body: { email, code, gesture: store.second },
      });
      saveLastIdentifier(email);
      hardReload();
    } catch (err) {
      authState.busy = false;
      setBusyButton(btn, false, "重置手势并登录");
      const msg = errorMessage(err);
      setViewError(msg);
      if (err.code === "OTP_INVALID" || err.code === "OTP_EXPIRED" || err.code === "OTP_TOO_MANY") {
        focusField("forgot-code");
      } else if (err.code === "ACCOUNT_DISABLED") {
        // Keep the detail visible; the user needs to contact the admin.
      }
    }
  }

  /* ------------------------------------------------------------------------
     Admin two-step verification (ADMIN_TOKEN challenge from /api/auth/login)
     ------------------------------------------------------------------------ */

  function bindAdminTokenView() {
    authState.busy = false;
    const form = document.getElementById("admin-token-form");
    const input = document.getElementById("admin-token-input");
    const btn = document.getElementById("admin-token-submit");
    const toggleBtn = document.getElementById("btn-toggle-admin-token");
    const valid = !!(authState.adminChallenge && authState.adminChallenge.challenge);
    if (input) {
      input.addEventListener("input", () => {
        input.removeAttribute("aria-invalid");
        clearViewError();
      });
    }
    if (toggleBtn && input) {
      toggleBtn.addEventListener("click", () => {
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        toggleBtn.setAttribute("aria-pressed", showing ? "false" : "true");
        toggleBtn.setAttribute("aria-label", showing ? "显示令牌" : "隐藏令牌");
        toggleBtn.innerHTML = ic(showing ? "eye" : "eyeOff", 18);
      });
    }
    if (!valid) {
      if (btn) btn.disabled = true;
      return;
    }
    ensureLoginLockTimer();
    if (!form) return;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      await handleAdminTokenSubmit();
    });
  }

  async function handleAdminTokenSubmit() {
    if (authState.busy || isLoginLocked()) return;
    const ch = authState.adminChallenge;
    if (!ch || !ch.challenge) {
      showGate({ view: "login", error: "管理员验证已失效，请重新登录。" });
      return;
    }
    const input = document.getElementById("admin-token-input");
    const btn = document.getElementById("admin-token-submit");
    const token = (input ? input.value : "").trim();
    if (!token) {
      if (input) {
        input.setAttribute("aria-invalid", "true");
        input.focus();
      }
      setViewError("请输入管理员令牌");
      return;
    }
    authState.busy = true;
    clearViewError();
    if (input) input.disabled = true;
    setBusyButton(btn, true, "验证中…");
    try {
      await requestJson("/api/auth/admin/verify-token", {
        method: "POST",
        body: { challenge: ch.challenge, token },
      });
      authState.busy = false;
      authState.adminChallenge = null;
      clearLoginLock();
      hardReload();
    } catch (err) {
      authState.busy = false;
      setBusyButton(btn, false, "验证");
      if (err.status === 429) {
        // Token failures share the 2-try / 60s lock with gesture failures.
        if (input) input.value = "";
        startLoginLock(retryWaitSeconds(err, 60));
        return;
      }
      if (err.code === "ADMIN_CHALLENGE_INVALID") {
        authState.adminChallenge = null;
        showGate({ view: "login", error: errorMessage(err) });
        return;
      }
      if (input) input.disabled = false;
      if (err.status === 401) {
        setViewError(errorMessage(err));
        if (input) {
          input.value = "";
          try {
            input.focus();
          } catch {}
        }
        return;
      }
      setViewError(errorMessage(err));
      if (input) input.value = "";
    }
  }

  /* ------------------------------------------------------------------------
     Pending review / blocked views
     ------------------------------------------------------------------------ */

  function clearPendingPoll() {
    if (authState.pendingPollId) {
      clearInterval(authState.pendingPollId);
      authState.pendingPollId = null;
    }
  }

  function startPendingPoll() {
    clearPendingPoll();
    authState.pendingPollId = setInterval(() => {
      if (authState.view !== "pending") return;
      if (document.visibilityState === "hidden") return;
      checkPendingStatus(false);
    }, PENDING_POLL_MS);
  }

  async function checkPendingStatus(manual = false) {
    if (authState.pendingChecking) return;
    authState.pendingChecking = true;
    const hint = document.getElementById("pending-hint");
    if (hint && manual) hint.textContent = "正在检查审核状态…";
    try {
      const s = await fetchSession();
      if (isActiveShape(s)) {
        authState.session = s;
        if (hint) hint.textContent = "审核已通过，正在进入 iTALK…";
        clearPendingPoll();
        hardReload();
        return;
      }
      if (isPendingShape(s)) {
        authState.session = s;
        if (hint) {
          hint.textContent = `仍待管理员确认 · 最近检查 ${formatTimeOfDay(new Date())}${manual ? "（已刷新）" : ""}`;
        }
        return;
      }
      if (s.authenticated) {
        authState.session = s;
        clearPendingPoll();
        showBlocked(s);
        return;
      }
      authState.session = s;
      clearPendingPoll();
      showGate({ view: defaultGateView(s), session: s });
      showAuthToast("登录状态已失效，请重新登录", 3200);
    } catch (err) {
      if (hint) hint.textContent = `检查失败：${errorMessage(err)}（稍后会自动重试）`;
    } finally {
      authState.pendingChecking = false;
    }
  }

  function bindPendingView() {
    const refreshBtn = document.getElementById("btn-pending-refresh");
    const logoutBtn = document.getElementById("btn-pending-logout");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", async () => {
        if (authState.pendingChecking) return;
        refreshBtn.disabled = true;
        try {
          await checkPendingStatus(true);
        } finally {
          const still = document.getElementById("btn-pending-refresh");
          if (still) still.disabled = false;
        }
      });
    }
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        if (logoutBtn.disabled) return;
        logoutBtn.disabled = true;
        try {
          await logout();
        } catch (err) {
          logoutBtn.disabled = false;
          showAuthToast(errorMessage(err), 3600);
        }
      });
    }
  }

  function bindBlockedView() {
    const refreshBtn = document.getElementById("btn-blocked-refresh");
    const logoutBtn = document.getElementById("btn-blocked-logout");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", async () => {
        if (refreshBtn.disabled) return;
        refreshBtn.disabled = true;
        try {
          await recheckSessionAndRoute();
        } finally {
          const still = document.getElementById("btn-blocked-refresh");
          if (still) still.disabled = false;
        }
      });
    }
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        if (logoutBtn.disabled) return;
        logoutBtn.disabled = true;
        try {
          await logout();
        } catch (err) {
          logoutBtn.disabled = false;
          showAuthToast(errorMessage(err), 3600);
        }
      });
    }
  }

  function bindGateView(view) {
    if (view === "login") bindLoginView();
    else if (view === "signup") bindSignupView();
    else if (view === "forgot") bindForgotView();
    else if (view === "admin-token") bindAdminTokenView();
    else if (view === "pending") bindPendingView();
    else if (view === "blocked") bindBlockedView();
    // landing uses delegated data-goto / data-guest-start; error uses [data-auth-retry-boot]
  }

  /* ------------------------------------------------------------------------
     Guest Trial — full-screen view, timers, recording, M10/M19, replay
     ------------------------------------------------------------------------ */

  function guestWarmup() {
    return (guest.combo && guest.combo.warmup) || {};
  }

  function guestPractice() {
    return (guest.combo && guest.combo.practice) || {};
  }

  function guestStepIndex() {
    if (guest.phase === "intro" || guest.phase === "warmup_running") return 0;
    if (guest.phase === "practice_done") return 2;
    return 1;
  }

  function guestTopbarHtml() {
    return `
      <header class="guest-topbar">
        <div class="guest-brand">
          <span class="guest-brand-mark" aria-hidden="true">${ic("brandWave", 17)}</span>
          <span>即席 iTALK</span>
          <span class="guest-tag">游客试玩</span>
        </div>
        <button class="icon-btn guest-exit" type="button" data-guest-action="exit" aria-label="退出游客试玩">${ic("x", 20)}</button>
      </header>`;
  }

  function guestStepsHtml(activeIdx) {
    const labels = ["热身 30s", "实战 90s", "回放"];
    const items = labels
      .map((label, i) => {
        const cls = i === activeIdx ? "is-active" : i < activeIdx ? "is-done" : "";
        const marker = i < activeIdx ? "✓" : String(i + 1);
        return `<li class="guest-step ${cls}" ${i === activeIdx ? 'aria-current="step"' : ""}><i aria-hidden="true">${marker}</i>${label}</li>${
          i < labels.length - 1 ? '<li class="guest-step-connector" aria-hidden="true"></li>' : ""
        }`;
      })
      .join("");
    return `<ol class="guest-steps" aria-label="试玩步骤（共 3 步）">${items}</ol>`;
  }

  function openGuestView(res) {
    const combo = res && res.combo ? res.combo : null;
    if (!combo || !combo.warmup || !combo.practice) {
      setLandingGuestNote("游客试玩暂时不可用，请稍后再试。");
      return;
    }
    clearGuestTimers();
    revokeGuestAudioUrl();
    guest.active = true;
    guest.phase = "intro";
    guest.combo = combo;
    guest.guestTrialId = res.guest_trial_id || null;
    guest.warmupSec = Number(res.warmup_seconds) > 0 ? Number(res.warmup_seconds) : 30;
    guest.practiceSec = Number(res.practice_seconds) > 0 ? Number(res.practice_seconds) : 90;
    guest.notice = res.notice ? String(res.notice) : "";
    guest.micError = null;
    guest.audioBlob = null;
    guest.audioUrl = null;
    guest.audioSec = 0;
    guest.busy = false;
    guest.finishing = false;
    guest.recording = false;
    guest.paused = false;
    guest.m10Triggered = false;
    guest.m19Triggered = false;
    guest.warmupStartedAt = 0;
    guest.lastCardIndex = -1;
    guest.practiceElapsedBaseMs = 0;
    guest.practiceRunningSince = 0;
    if (!els.guestView) return;
    els.guestView.classList.remove("hidden");
    syncScrollLock();
    renderGuest();
  }

  function exitGuestToGate(targetView) {
    if (!guest.active) return;
    const ok = window.confirm("退出游客试玩？本次机会不退还，当前录音与回放也会清除。");
    if (!ok) return;
    teardownGuest();
    authState.guestChecked = false;
    authState.guestNotice = null;
    showGate({ view: targetView || "landing" });
  }

  function teardownGuest() {
    clearGuestTimers();
    if (guest.recording) {
      guest.recording = false;
      try {
        const app = window.__iTALK_APP__;
        if (app && typeof app.stopMicCapture === "function") app.stopMicCapture();
      } catch {}
    }
    try {
      const app = window.__iTALK_APP__;
      if (app && app.state) {
        app.state.pausedForInterrupt = false;
        if (app.state.stream) app.state.stream.getAudioTracks().forEach((t) => (t.enabled = true));
      }
    } catch {}
    revokeGuestAudioUrl();
    guest.audioBlob = null;
    guest.audioSec = 0;
    guest.micError = null;
    guest.paused = false;
    guest.busy = false;
    guest.finishing = false;
    guest.recording = false;
    guest.practiceRunningSince = 0;
    guest.practiceElapsedBaseMs = 0;
    guest.phase = "idle";
    guest.combo = null;
    guest.active = false;
    if (els.guestView) {
      els.guestView.classList.add("hidden");
      els.guestView.innerHTML = "";
      try {
        els.guestView.scrollTop = 0;
      } catch {}
    }
    syncScrollLock();
  }

  function revokeGuestAudioUrl() {
    if (guest.audioUrl) {
      try {
        URL.revokeObjectURL(guest.audioUrl);
      } catch {}
      guest.audioUrl = null;
    }
  }

  function clearGuestTimers() {
    if (guest.timerId) {
      clearInterval(guest.timerId);
      guest.timerId = null;
    }
    if (guest.m19ResumeTimer) {
      clearTimeout(guest.m19ResumeTimer);
      guest.m19ResumeTimer = null;
    }
    try {
      if (window.speechSynthesis) window.speechSynthesis.cancel();
    } catch {}
    try {
      const app = window.__iTALK_APP__;
      if (app && app.state && app.state.pausedForInterrupt) {
        app.state.pausedForInterrupt = false;
        if (app.state.stream) app.state.stream.getAudioTracks().forEach((t) => (t.enabled = true));
      }
    } catch {}
  }

  function guestMicErrorCardHtml() {
    const e = guest.micError;
    if (!e) return "";
    return `
      <section class="mic-permission-card" role="alert">
        <strong>${ic("alertTriangle", 17)} ${esc(e.title || "无法启动麦克风")}</strong>
        <p>${esc(e.description || "浏览器未能启动录音，请检查麦克风权限后重试。")}</p>
        ${e.systemHint ? `<p class="mic-permission-system">${esc(e.systemHint)}</p>` : ""}
        <div class="mic-permission-actions">
          <button type="button" class="btn-primary" data-guest-action="begin-recording">${ic("refresh", 17)} 重试麦克风并开始实战</button>
          <button type="button" class="btn-ghost" data-guest-action="exit">${ic("arrowLeft", 17)} 返回首页</button>
        </div>
      </section>`;
  }

  function guestIntroHtml() {
    const w = guestWarmup();
    const pr = guestPractice();
    const warmupSub = w.title || w.goal || w.text || "开口跟练，不计分";
    const practiceSub = pr.title || pr.goal || "90 秒即兴实战";
    return `
      <div class="guest-stage-head">
        <span class="guest-kicker">${ic("sparkles", 15)} 游客试玩 · 仅一次</span>
      </div>
      <h1 class="guest-title">3 分钟，直接开口试一次</h1>
      <p class="guest-lead">30 秒热身 + 90 秒实战。不保存录音、不做 AI 评分；实战结束后可在本机完整回放。</p>
      <div class="guest-plan">
        <div class="guest-plan-step">
          <span class="guest-plan-num" aria-hidden="true">1</span>
          <div class="guest-plan-body"><strong>30 秒热身 · ${esc(w.name || "热身")}</strong><span>${esc(warmupSub)}</span></div>
        </div>
        <div class="guest-plan-step">
          <span class="guest-plan-num" aria-hidden="true">2</span>
          <div class="guest-plan-body"><strong>90 秒实战 · ${esc(pr.name || "即兴实战")}</strong><span>${esc(practiceSub)}</span></div>
        </div>
        <div class="guest-plan-step">
          <span class="guest-plan-num" aria-hidden="true">3</span>
          <div class="guest-plan-body"><strong>本机完整回放</strong><span>仅存于浏览器内存，离开即清除</span></div>
        </div>
      </div>
      <div class="guest-actions">
        <button class="btn-primary" type="button" data-guest-action="begin-warmup">开始 30 秒热身 ${ic("arrowRight", 17)}</button>
        <button class="guest-text-btn" type="button" data-guest-action="exit">返回首页</button>
      </div>`;
  }

  function guestWarmupStageHtml(w) {
    const code = String(w.code || "").toUpperCase();
    if (code === "M01" && Array.isArray(w.cards) && w.cards.length) {
      const first = w.cards[0] || {};
      return `
        <span class="guest-kicker" id="guest-m01-counter">第 1 / ${w.cards.length} 张 · 立刻喊出无关词</span>
        <div class="flash-medallion" aria-hidden="true"><div class="flash-emoji" id="guest-m01-emoji">${esc(first.emoji || "")}</div></div>
        <h2 class="flash-word" id="guest-m01-word">${esc(first.word || "")}</h2>
        <p class="guest-lead guest-lead-compact">避开原词，每 ${((Number(w.interval_ms) || 2500) / 1000).toFixed(1).replace(/\.0$/, "")} 秒闪现一张，脱口说出任意无关词。</p>
        <div class="guest-cadence" aria-hidden="true"><div class="guest-cadence-fill" id="guest-m01-cadence"></div></div>`;
    }
    if (code === "M24" && Array.isArray(w.sentences) && w.sentences.length) {
      return `
        <span class="guest-kicker">${ic("wind", 15)} ${esc(w.title || "落地收尾朗读")}</span>
        <div class="guest-sentence-list" id="guest-m24-list">
          ${w.sentences
            .map((s, i) => `<div class="guest-sentence ${i === 0 ? "is-active" : ""}" data-gsidx="${i}">${i + 1}. ${esc(s)}</div>`)
            .join("")}
        </div>
        <p class="guest-lead guest-lead-compact">每句末尾把气吐尽，停顿 1 秒再读下一句。</p>`;
    }
    const text = w.text || w.prompt || w.goal || "跟着题面开口练习 30 秒。";
    const reps = Math.max(1, Number(w.target_reps || 3));
    const isLong = String(text).length > 34;
    return `
      <span class="guest-kicker">${ic("mouth", 15)} ${esc(w.title || w.name || "30 秒热身")}</span>
      <h2 class="guest-twister-text ${isLong ? "is-long" : ""}">${esc(text)}</h2>
      ${
        code === "M02"
          ? `<div class="guest-reps" aria-label="连读 ${reps} 遍提示">${Array.from({ length: reps }, (_, i) => `<span class="guest-rep tabular">${i + 1}</span>`).join("")}</div>
             <p class="guest-lead guest-lead-compact">30 秒内清晰连读 ${reps} 遍，重在字字清楚。</p>`
          : ""
      }`;
  }

  function guestWarmupRunningHtml() {
    const w = guestWarmup();
    const totalMs = guest.warmupSec * 1000;
    return `
      <div class="guest-stage-head">
        <span class="guest-kicker">${ic("clock", 15)} 第 1 步 / 共 2 步 · ${guest.warmupSec} 秒热身</span>
        <div class="guest-timer is-live" id="guest-timer" role="timer" aria-label="热身剩余时间">${ic("clock", 15)}<span id="guest-timer-text">${formatClock(totalMs)}</span></div>
      </div>
      <h1 class="guest-title">${esc(w.name || "30 秒热身")}</h1>
      <section class="guest-prompt-card" aria-label="热身体面">${guestWarmupStageHtml(w)}</section>
      <div class="guest-progress" role="progressbar" aria-label="热身倒计时进度" aria-valuemin="0" aria-valuemax="${guest.warmupSec}" aria-valuenow="${guest.warmupSec}">
        <div class="guest-progress-fill" id="guest-progress-fill" style="width:100%"></div>
      </div>
      <div class="guest-note">${ic("mic", 16)}<span>跟着题面开口练，不计分、不录音；倒计时结束进入实战。</span></div>`;
  }

  function guestWarmupDoneHtml() {
    return `
      <div class="guest-stage-head">
        <span class="guest-kicker">${ic("check", 15)} 第 1 步已完成</span>
      </div>
      <div class="guest-done-hero">
        <span class="guest-done-badge" aria-hidden="true">${ic("check", 24)}</span>
        <div>
          <h1 class="guest-title">热身完成</h1>
          <p class="guest-lead">接下来 ${guest.practiceSec} 秒实战会录音，结束后仅在本机回放。</p>
        </div>
      </div>
      <div class="guest-actions">
        <button class="btn-primary" type="button" data-guest-action="begin-practice-ready">查看实战题面 ${ic("arrowRight", 17)}</button>
      </div>`;
  }

  function guestPracticeReadyHtml() {
    const pr = guestPractice();
    const roadsigns = Array.isArray(pr.roadsigns) ? pr.roadsigns : [];
    return `
      <div class="guest-stage-head">
        <span class="guest-kicker">${ic("mic", 15)} 第 2 步 / 共 2 步 · ${guest.practiceSec} 秒实战</span>
        <div class="guest-timer">${ic("clock", 15)} ${formatClock(guest.practiceSec * 1000)}</div>
      </div>
      <span class="guest-kicker">${esc(pr.name || "即兴实战")}${pr.framework ? ` · ${esc(pr.framework)}` : ""}</span>
      <h1 class="guest-prompt-title">${esc(pr.title || "90 秒即兴实战")}</h1>
      <p class="guest-lead">${esc(pr.prompt || pr.goal || "")}</p>
      ${
        roadsigns.length
          ? `<div class="roadsign-grid" aria-label="表达路标">
              ${roadsigns
                .map(
                  (r, idx) => `<div class="roadsign ${idx === 0 ? "active" : ""}"><strong>${esc(r.label || "")}</strong><span>${esc(r.hint || "")}</span></div>`
                )
                .join("")}
            </div>`
          : ""
      }
      ${guestMicErrorCardHtml()}
      <div class="guest-note">${ic("shield", 16)}<span>录音仅保存在本机内存，不上传、不评分。到点自动停止，满 5 秒可提前结束。</span></div>
      <div class="guest-actions">
        <button class="btn-primary" type="button" data-guest-action="begin-recording" ${guest.busy ? "disabled" : ""}>
          ${guest.busy ? "正在启动麦克风…" : `${ic("mic", 18)} 开始 ${guest.practiceSec} 秒实战并录音`}
        </button>
      </div>`;
  }

  function guestPracticeRecordingHtml() {
    const pr = guestPractice();
    return `
      <div class="guest-stage-head">
        <span class="guest-kicker">${ic("mic", 15)} 第 2 步 · 实战录音中</span>
        <div class="guest-timer is-live" id="guest-timer" role="timer" aria-label="实战剩余时间">${ic("clock", 15)}<span id="guest-timer-text">${formatClock(guest.practiceSec * 1000)}</span></div>
      </div>
      <h1 class="guest-prompt-title">${esc(pr.title || "90 秒即兴实战")}</h1>
      <p class="guest-lead guest-lead-compact">${esc(pr.prompt || "")}</p>
      <section id="guest-dynamic-banner" class="alert-card is-gold guest-dynamic-banner hidden" role="status" aria-live="polite"></section>
      <div class="guest-progress" role="progressbar" aria-label="实战倒计时进度" aria-valuemin="0" aria-valuemax="${guest.practiceSec}" aria-valuenow="${guest.practiceSec}">
        <div class="guest-progress-fill" id="guest-progress-fill" style="width:100%"></div>
      </div>
      <section class="guest-rec-stage" aria-label="录音区">
        <button class="mic-orb-btn" id="guest-mic-orb" type="button" data-guest-action="finish-recording" aria-label="结束录音并听回放">
          <span class="mic-orb-ring" id="guest-orb-ring"></span>
          <span class="mic-orb-core" id="guest-orb-core">${ic("stop", 22)}</span>
        </button>
        <div class="waveform guest-waveform recording" id="guest-wave" aria-hidden="true">
          ${Array.from({ length: 21 }, () => '<div class="wave-bar"></div>').join("")}
        </div>
        <p class="guest-rec-status" id="guest-rec-status" role="status" aria-live="polite">正在录音 · 已录制 0 秒</p>
        <p class="guest-rec-sub" id="guest-rec-hint">满 5 秒后可点「结束并听回放」，${guest.practiceSec} 秒到点会自动停止。</p>
      </section>
      <div class="guest-actions">
        <button class="btn-primary" id="guest-finish-btn" type="button" data-guest-action="finish-recording" disabled>${ic("check", 18)} 结束并听回放</button>
      </div>`;
  }

  function guestPracticeDoneHtml() {
    const pr = guestPractice();
    const hasAudio = !!guest.audioUrl;
    return `
      <div class="guest-stage-head">
        <span class="guest-kicker">${ic("check", 15)} 第 2 步完成 · 本机回放</span>
        <div class="guest-timer">${ic("volume", 15)} ${formatClock(guest.audioSec * 1000)}</div>
      </div>
      <div class="guest-done-hero">
        <span class="guest-done-badge" aria-hidden="true">${ic("volume", 24)}</span>
        <div>
          <h1 class="guest-title">听听你刚才的表达</h1>
          <p class="guest-lead">完整录音仅保存在当前浏览器内存，未上传、未分析。</p>
        </div>
      </div>
      ${
        hasAudio
          ? `<section class="guest-replay-card" aria-label="完整回放">
              <div class="guest-replay-meta">
                <span class="guest-kicker">${ic("volume", 15)} ${esc(pr.title || "本次实战录音")}</span>
                <span class="guest-memory-chip">仅本机内存</span>
              </div>
              <audio id="guest-audio" class="guest-audio" controls preload="metadata" src="${esc(guest.audioUrl)}" aria-label="本次实战完整录音回放"></audio>
              <div class="guest-replay-actions">
                <button class="btn-ghost" type="button" data-guest-action="replay-audio">${ic("play", 16)} 完整回放</button>
              </div>
            </section>`
          : `<div class="guest-note">${ic("alertTriangle", 16)}<span>回放暂不可用，请返回首页后重新试玩。</span></div>`
      }
      <div class="guest-actions">
        <button class="btn-primary" type="button" data-guest-action="guest-signup">注册 ${ic("arrowRight", 17)}</button>
        <button class="guest-text-btn" type="button" data-guest-action="exit">返回首页</button>
      </div>`;
  }

  function guestBodyHtml() {
    switch (guest.phase) {
      case "intro":
        return guestIntroHtml();
      case "warmup_running":
        return guestWarmupRunningHtml();
      case "warmup_done":
        return guestWarmupDoneHtml();
      case "practice_ready":
        return guestPracticeReadyHtml();
      case "practice_recording":
        return guestPracticeRecordingHtml();
      case "practice_done":
        return guestPracticeDoneHtml();
      default:
        return guestIntroHtml();
    }
  }

  function renderGuest() {
    if (!els.guestView) return;
    els.guestView.innerHTML = `
      <div class="guest-shell">
        ${guestTopbarHtml()}
        ${guestStepsHtml(guestStepIndex())}
        <div class="guest-body">${guestBodyHtml()}</div>
      </div>`;
    try {
      els.guestView.scrollTop = 0;
    } catch {}
  }

  /* ---------------- Guest warm-up timer ---------------- */

  function startGuestWarmup() {
    if (guest.phase !== "intro") return;
    guest.phase = "warmup_running";
    guest.warmupStartedAt = Date.now();
    guest.lastCardIndex = -1;
    renderGuest();
    startGuestWarmupTimer();
  }

  function startGuestWarmupTimer() {
    clearInterval(guest.timerId);
    const totalMs = guest.warmupSec * 1000;
    const tick = () => {
      if (guest.phase !== "warmup_running") return;
      const elapsed = Math.min(totalMs, Date.now() - guest.warmupStartedAt);
      const remaining = Math.max(0, totalMs - elapsed);
      updateGuestWarmupUI(elapsed, remaining, totalMs);
      if (remaining <= 0) {
        clearInterval(guest.timerId);
        guest.timerId = null;
        guest.phase = "warmup_done";
        renderGuest();
      }
    };
    guest.timerId = setInterval(tick, 200);
    tick();
  }

  function updateGuestWarmupUI(elapsedMs, remainingMs, totalMs) {
    const remainingSec = Math.max(0, Math.ceil(remainingMs / 1000));
    const timerText = document.getElementById("guest-timer-text");
    if (timerText) timerText.textContent = formatClock(remainingMs);
    const timerEl = document.getElementById("guest-timer");
    if (timerEl) timerEl.classList.toggle("is-warn", remainingSec <= 5 && remainingSec > 0);
    const fill = document.getElementById("guest-progress-fill");
    if (fill) fill.style.width = `${totalMs > 0 ? Math.max(0, Math.min(100, (remainingMs / totalMs) * 100)) : 0}%`;
    const bar = els.guestView ? els.guestView.querySelector('[role="progressbar"]') : null;
    if (bar) bar.setAttribute("aria-valuenow", String(remainingSec));

    const w = guestWarmup();
    const code = String(w.code || "").toUpperCase();
    if (code === "M01" && Array.isArray(w.cards) && w.cards.length) {
      const interval = Math.max(500, Number(w.interval_ms) || 2500);
      const idx = Math.min(w.cards.length - 1, Math.floor(elapsedMs / interval));
      if (idx !== guest.lastCardIndex) {
        guest.lastCardIndex = idx;
        const card = w.cards[idx] || {};
        const emojiEl = document.getElementById("guest-m01-emoji");
        const wordEl = document.getElementById("guest-m01-word");
        const counterEl = document.getElementById("guest-m01-counter");
        if (emojiEl) emojiEl.textContent = card.emoji || "";
        if (wordEl) wordEl.textContent = card.word || "";
        if (counterEl) counterEl.textContent = `第 ${idx + 1} / ${w.cards.length} 张 · 立刻喊出无关词`;
      }
      const since = elapsedMs % interval;
      const cadence = document.getElementById("guest-m01-cadence");
      if (cadence) cadence.style.width = `${Math.max(4, Math.round((since / interval) * 100))}%`;
    } else if (code === "M24" && Array.isArray(w.sentences) && w.sentences.length) {
      const total = w.sentences.length;
      const perSec = Math.max(4, Math.floor(28 / total));
      const activeIdx = Math.min(total - 1, Math.floor(elapsedMs / 1000 / perSec));
      const list = document.getElementById("guest-m24-list");
      if (list) {
        list.querySelectorAll(".guest-sentence").forEach((el, i) => el.classList.toggle("is-active", i === activeIdx));
      }
    }
  }

  /* ---------------- Guest practice recording ---------------- */

  async function beginGuestPractice() {
    if (guest.busy || guest.phase !== "practice_ready") return;
    const app = window.__iTALK_APP__;
    if (!app || typeof app.startMicCapture !== "function" || typeof app.stopMicCapture !== "function") {
      guest.micError = {
        title: "录音组件尚未就绪",
        description: "页面脚本还没有加载完成，请刷新页面后重试。",
        systemHint: "",
      };
      renderGuest();
      return;
    }
    guest.busy = true;
    guest.micError = null;
    if (app.state) app.state.micError = null;
    renderGuest();
    try {
      await app.startMicCapture((vol, freq) => paintGuestWave(vol, freq));
      guest.busy = false;
      guest.finishing = false;
      guest.phase = "practice_recording";
      guest.recording = true;
      guest.paused = false;
      guest.m10Triggered = false;
      guest.m19Triggered = false;
      guest.practiceElapsedBaseMs = 0;
      guest.practiceRunningSince = 0;
      renderGuest();
      startGuestPracticeTimer();
    } catch (err) {
      guest.busy = false;
      guest.recording = false;
      const guidance =
        (app.state && app.state.micError) ||
        (typeof app.getMicErrorGuidance === "function" ? app.getMicErrorGuidance(err) : null) || {
          title: "无法启动麦克风",
          description: (err && err.message) || "浏览器未能启动录音，请检查麦克风权限后重试。",
          systemHint: "请允许浏览器访问麦克风后点击下方按钮重试。",
        };
      guest.micError = guidance;
      guest.phase = "practice_ready";
      renderGuest();
    }
  }

  function paintGuestWave(vol, freq) {
    const bars = els.guestView ? els.guestView.querySelectorAll("#guest-wave .wave-bar") : [];
    bars.forEach((bar, i) => {
      const v = freq && freq.length ? (freq[i % freq.length] || 0) / 255 : 0;
      const h = Math.max(6, Math.round(8 + v * 28));
      bar.style.height = `${h}px`;
    });
    const ring = document.getElementById("guest-orb-ring");
    if (ring && !guest.paused) {
      const scale = 1 + Math.min(0.45, (Number(vol) || 0) * 1.4);
      ring.style.transform = `scale(${scale.toFixed(2)})`;
    }
  }

  function guestPracticeElapsedMs() {
    return guest.practiceElapsedBaseMs + (guest.practiceRunningSince ? Date.now() - guest.practiceRunningSince : 0);
  }

  function startGuestPracticeTimer() {
    clearInterval(guest.timerId);
    guest.practiceElapsedBaseMs = 0;
    guest.practiceRunningSince = Date.now();
    guest.paused = false;
    guest.m10Triggered = false;
    guest.m19Triggered = false;
    const totalMs = guest.practiceSec * 1000;
    const tick = () => {
      if (guest.phase !== "practice_recording") return;
      if (guest.paused) {
        updateGuestPracticeUI();
        return;
      }
      const elapsed = guestPracticeElapsedMs();
      const pr = guestPractice();
      if (pr.code === "M10" && !guest.m10Triggered && elapsed >= (Number(pr.inject_at_sec) || 35) * 1000) {
        triggerGuestM10(pr);
      }
      if (pr.code === "M19" && !guest.m19Triggered && elapsed >= (Number(pr.interrupt_at_sec) || 32) * 1000) {
        triggerGuestM19(pr);
      }
      updateGuestPracticeUI();
      if (elapsed >= totalMs) {
        clearInterval(guest.timerId);
        guest.timerId = null;
        finishGuestPractice(true);
      }
    };
    guest.timerId = setInterval(tick, 200);
    tick();
  }

  function updateGuestPracticeUI() {
    const elapsed = Math.min(guest.practiceSec * 1000, guestPracticeElapsedMs());
    const remaining = Math.max(0, guest.practiceSec * 1000 - elapsed);
    const elapsedSec = Math.floor(elapsed / 1000);
    const timerText = document.getElementById("guest-timer-text");
    if (timerText) timerText.textContent = formatClock(remaining);
    const timerEl = document.getElementById("guest-timer");
    if (timerEl) timerEl.classList.toggle("is-warn", remaining <= 5000 && remaining > 0);
    const fill = document.getElementById("guest-progress-fill");
    if (fill) {
      fill.style.width = `${guest.practiceSec > 0 ? Math.max(0, Math.min(100, (remaining / (guest.practiceSec * 1000)) * 100)) : 0}%`;
    }
    const bar = els.guestView ? els.guestView.querySelector('[role="progressbar"]') : null;
    if (bar) bar.setAttribute("aria-valuenow", String(Math.ceil(remaining / 1000)));
    const status = document.getElementById("guest-rec-status");
    if (status) {
      status.textContent = guest.paused
        ? "对方正在插话 · 听完后用「肯定 + 复述」接住，再继续表达"
        : `正在录音 · 已录制 ${elapsedSec} 秒`;
    }
    const finishBtn = document.getElementById("guest-finish-btn");
    if (finishBtn) finishBtn.disabled = !!guest.paused || elapsedSec < 5;
    const orb = document.getElementById("guest-mic-orb");
    if (orb) orb.classList.toggle("paused", !!guest.paused);
    const hint = document.getElementById("guest-rec-hint");
    if (hint) {
      hint.textContent = guest.paused
        ? "插话结束后会自动恢复录音与倒计时。"
        : `满 5 秒后可点「结束并听回放」，${guest.practiceSec} 秒到点会自动停止。`;
    }
  }

  function triggerGuestM10(pr) {
    guest.m10Triggered = true;
    const banner = document.getElementById("guest-dynamic-banner");
    const word = pr.inject_word || "咖啡杯";
    if (banner) {
      banner.classList.remove("hidden");
      banner.innerHTML = `
        <div class="alert-card-head">${ic("boltFill", 15)} 突发词空降 · 请在 10 秒内自然融入</div>
        <div style="font-size:18px;font-weight:800;color:var(--ink);">【${esc(word)}】</div>
        <div class="secondary" style="font-size:12.5px;">用比喻或具体例子把「${esc(word)}」编进你的观点里</div>`;
    }
    vibrate([100, 60, 100]);
  }

  function triggerGuestM19(pr) {
    guest.m19Triggered = true;
    guest.paused = true;
    guest.practiceElapsedBaseMs += guest.practiceRunningSince ? Date.now() - guest.practiceRunningSince : 0;
    guest.practiceRunningSince = 0;
    const app = window.__iTALK_APP__;
    try {
      if (app && app.state) {
        app.state.pausedForInterrupt = true;
        if (app.state.stream) app.state.stream.getAudioTracks().forEach((t) => (t.enabled = false));
      }
    } catch {}
    const text = pr.interrupt_text || "等一下，我打断一下，你说的这个方案预算和排期怎么解决？";
    const speaker = pr.interrupt_speaker || "评审提问";
    const banner = document.getElementById("guest-dynamic-banner");
    if (banner) {
      banner.classList.remove("hidden");
      banner.innerHTML = `
        <div class="alert-card-head">${ic("messageAlert", 15)} ${esc(speaker)} 突然插话</div>
        <div style="font-size:14.5px;font-weight:800;line-height:1.45;color:var(--ink);">“${esc(text)}”</div>
        <div class="muted">接招策略：先肯定 → 提炼复述 → 拉回主线（录音与倒计时已暂停）</div>`;
    }
    updateGuestPracticeUI();

    let resumed = false;
    const resume = () => {
      if (resumed) return;
      resumed = true;
      if (guest.m19ResumeTimer) {
        clearTimeout(guest.m19ResumeTimer);
        guest.m19ResumeTimer = null;
      }
      resumeGuestM19();
    };
    try {
      if (window.speechSynthesis && typeof window.SpeechSynthesisUtterance !== "undefined") {
        window.speechSynthesis.cancel();
        const utter = new window.SpeechSynthesisUtterance(text);
        const isEnglish = !/[\u4e00-\u9fff]/.test(text);
        utter.lang = isEnglish ? "en-US" : "zh-CN";
        utter.rate = isEnglish ? 1.0 : 1.08;
        utter.onend = resume;
        utter.onerror = resume;
        window.speechSynthesis.speak(utter);
        guest.m19ResumeTimer = setTimeout(resume, 7500);
      } else {
        guest.m19ResumeTimer = setTimeout(resume, 3500);
      }
    } catch {
      guest.m19ResumeTimer = setTimeout(resume, 3500);
    }
  }

  function resumeGuestM19() {
    if (!guest.active || guest.phase !== "practice_recording") return;
    guest.paused = false;
    guest.practiceRunningSince = Date.now();
    try {
      const app = window.__iTALK_APP__;
      if (app && app.state) {
        app.state.pausedForInterrupt = false;
        if (app.state.stream) app.state.stream.getAudioTracks().forEach((t) => (t.enabled = true));
      }
    } catch {}
    const banner = document.getElementById("guest-dynamic-banner");
    if (banner) {
      banner.innerHTML = `
        <div class="alert-card-head">${ic("mic", 15)} 麦克风已恢复 · 用「肯定 + 复述」接住并拉回主线</div>
        <div class="muted">倒计时已继续，继续完成你的 90 秒表达。</div>`;
    }
    updateGuestPracticeUI();
  }

  async function finishGuestPractice(auto = false) {
    if (guest.finishing || guest.phase !== "practice_recording") return;
    const elapsed = Math.min(guest.practiceSec * 1000, guestPracticeElapsedMs());
    if (guest.paused) {
      if (!auto) showAuthToast("正在播放插话，请听完并接招后再结束录音");
      return;
    }
    if (!auto && elapsed < 5000) {
      showAuthToast("至少录满 5 秒后再结束，或等倒计时到点自动停止");
      return;
    }
    guest.finishing = true;
    if (guest.timerId) {
      clearInterval(guest.timerId);
      guest.timerId = null;
    }
    if (guest.m19ResumeTimer) {
      clearTimeout(guest.m19ResumeTimer);
      guest.m19ResumeTimer = null;
    }
    try {
      if (window.speechSynthesis) window.speechSynthesis.cancel();
    } catch {}
    guest.recording = false;
    const app = window.__iTALK_APP__;
    let blob = null;
    try {
      if (app && typeof app.stopMicCapture === "function") blob = await app.stopMicCapture();
    } catch {}
    guest.finishing = false;
    if (app && app.state) app.state.pausedForInterrupt = false;
    if (guest.phase !== "practice_recording") return; // user exited while stopping
    const audioSec = Math.max(1, Math.round(elapsed / 1000));
    if (!blob || blob.size < 1000) {
      guest.phase = "practice_ready";
      guest.micError = {
        title: "录音内容过短",
        description: "这次没有录到足够的声音，无法生成回放。你可以重新开始一次 90 秒实战，本次游客试玩机会仍保留在本页。",
        systemHint: "请确认麦克风权限已允许，并靠近麦克风清楚发声后重试。",
      };
      renderGuest();
      return;
    }
    revokeGuestAudioUrl();
    guest.audioBlob = blob;
    guest.audioSec = audioSec;
    try {
      guest.audioUrl = URL.createObjectURL(blob);
    } catch {
      guest.phase = "practice_ready";
      guest.micError = {
        title: "无法生成回放",
        description: "浏览器未能创建本地回放地址，请更换现代浏览器后重试。",
        systemHint: "",
      };
      renderGuest();
      return;
    }
    guest.micError = null;
    guest.phase = "practice_done";
    renderGuest();
  }

  function toggleGuestReplay() {
    const audio = document.getElementById("guest-audio");
    if (!audio) return;
    try {
      if (audio.paused) {
        const p = audio.play();
        if (p && typeof p.catch === "function") {
          p.catch(() => showAuthToast("回放未能开始，请直接点击音频控件播放"));
        }
      } else {
        audio.pause();
      }
    } catch {
      showAuthToast("回放未能开始，请直接点击音频控件播放");
    }
  }

  /* ------------------------------------------------------------------------
     Delegated events
     ------------------------------------------------------------------------ */

  function bindDelegatedEvents() {
    if (els.gate) {
      els.gate.addEventListener("click", (e) => {
        const target = e.target;
        if (!target || !target.closest) return;
        const goto = target.closest("[data-goto]");
        if (goto) {
          e.preventDefault();
          handleGoto(goto.dataset.goto);
          return;
        }
        const autoLoginBtn = target.closest("[data-local-auto-login]");
        if (autoLoginBtn) {
          e.preventDefault();
          enterLocalSandbox();
          return;
        }
        const guestBtn = target.closest("[data-guest-start]");
        if (guestBtn) {
          e.preventDefault();
          startGuestTrial();
          return;
        }
        const motionBtn = target.closest("[data-motion-toggle]");
        if (motionBtn) {
          e.preventDefault();
          authState.landingMotionPaused = !authState.landingMotionPaused;
          const paused = authState.landingMotionPaused;
          const stage = els.gate.querySelector(".landing-resonance");
          if (stage) stage.classList.toggle("is-paused", paused);
          motionBtn.setAttribute("aria-label", paused ? "播放动效" : "暂停动效");
          motionBtn.innerHTML = ic(paused ? "play" : "pause", 13);
          return;
        }
        const retryBoot = target.closest("[data-auth-retry-boot]");
        if (retryBoot) {
          e.preventDefault();
          recheckSessionAndRoute();
        }
      });
    }

    if (els.guestView) {
      els.guestView.addEventListener("click", (e) => {
        const target = e.target;
        if (!target || !target.closest) return;
        const trigger = target.closest("[data-guest-action]");
        if (!trigger || !guest.active) return;
        const action = trigger.dataset.guestAction;
        if (action === "exit") {
          exitGuestToGate("landing");
        } else if (action === "guest-signup") {
          exitGuestToGate("signup");
        } else if (action === "begin-warmup") {
          startGuestWarmup();
        } else if (action === "begin-practice-ready") {
          guest.phase = "practice_ready";
          guest.micError = null;
          renderGuest();
        } else if (action === "begin-recording") {
          e.preventDefault();
          beginGuestPractice();
        } else if (action === "finish-recording") {
          e.preventDefault();
          finishGuestPractice(false);
        } else if (action === "replay-audio") {
          e.preventDefault();
          toggleGuestReplay();
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
     Init & public API
     ------------------------------------------------------------------------ */

  function initAuthDom() {
    els.gate = document.getElementById("auth-gate");
    els.gateInner = document.getElementById("auth-gate-inner");
    els.guestView = document.getElementById("guest-view");
    els.toast = document.getElementById("auth-toast");
    if (!els.gate || !els.gateInner) return;
    authState.loginIdentifier = getLastIdentifier();
    authState.rememberEmail = true;
    authState.forgot.email = getLastIdentifier();
    authState.signup.invite = getInviteParam();
    authState.gateVisible = !els.gate.classList.contains("hidden");
    syncScrollLock();
    bindDelegatedEvents();
    window.addEventListener("pagehide", () => {
      if (guest.active) teardownGuest();
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && authState.view === "pending" && authState.gateVisible) {
        checkPendingStatus(false);
      }
    });
  }

  initAuthDom();

  window.__iTALK_AUTH__ = {
    ensureAuthenticated,
    handleUnauthorized,
    logout,
    showGate,
    showLoading,
    recheckSession: recheckSessionAndRoute,
    fetchSession,
    refreshGuestStatus: () => fetchGuestAvailability(true),
    getSession: () => authState.session,
    canAutoLogin,
    sandboxAutoLoginAvailable,
    enterLocalSandbox,
    closeGuest: teardownGuest,
    _state: authState,
    _guest: guest,
    _internals: {
      createGesturePad,
      appendGestureDot,
      gestureMidpoint,
      patternsEqual,
      normalizeSession,
      errorMessage,
      clearLastIdentifier,
      retryWaitSeconds,
    },
  };
})();
