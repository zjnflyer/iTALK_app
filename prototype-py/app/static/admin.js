/* ==========================================================================
   即席 iTALK — 管理台 /admin
   - Same-origin cookie session; the server is the source of truth for role checks.
   - 401/403 => explicit "no permission" view with a link back to the app.
   - All dynamic strings are escaped before entering innerHTML.
   - The rotated invite code is kept in memory only (never localStorage) so the
     plaintext exists exactly once.
   ========================================================================== */

(function () {
  "use strict";

  const state = {
    session: null,
    overview: null,
    logs: [],
    probeResults: null,
    probing: false,
    inviteReveal: null, // { code, expiresAt } — in-memory only
    view: "loading", // loading | admin | denied | error
    denied: null,
    error: "",
    busy: false,
    lastLoadedAt: null,
    scrollToInvite: false,
    flashTimer: null,
  };

  const els = { app: null, flash: null, error: null, account: null };

  /* ------------------------------------------------------------------------
     Icons, escaping & formatting
     ------------------------------------------------------------------------ */

  const ICON_PATHS = {
    brandWave:
      '<path d="M5 12v0"/><path d="M9 8v8"/><path d="M13 5v14"/><path d="M17 9v6"/><path d="M21 12v0"/>',
    refresh: '<path d="M20 5v5h-5"/><path d="M19.5 10A8 8 0 1 0 20 14"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M11.2 12.2L20 3.5"/><path d="M16.5 7l2.5 2.5"/><path d="M13.8 9.7l2 2"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M15 9V6.5A2.5 2.5 0 0 0 12.5 4H6.5A2.5 2.5 0 0 0 4 6.5v6A2.5 2.5 0 0 0 6.5 15H9"/>',
    lock: '<rect x="5" y="10" width="14" height="10" rx="2.5"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10"/>',
    alertTriangle:
      '<path d="M12 3.5L21 19H3L12 3.5z"/><path d="M12 9.5v4.5"/><circle cx="12" cy="16.5" r=".7" fill="currentColor" stroke="none"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v4.5l3 1.8"/>',
    users:
      '<circle cx="9" cy="8" r="3.2"/><path d="M2.8 19c.8-3 3.1-4.6 6.2-4.6s5.4 1.6 6.2 4.6"/><path d="M16 5.2a3 3 0 0 1 0 5.8"/><path d="M17.4 14.6c1.9.5 3.2 1.9 3.8 4.4"/>',
    logout:
      '<path d="M10 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M14 8l4 4-4 4"/><path d="M18 12H9"/>',
    chart: '<path d="M4 19h16"/><path d="M7 16V9"/><path d="M12 16V5"/><path d="M17 16v-4"/>',
  };

  function icon(name, size = 18) {
    const s = Number(size) || 18;
    return `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${ICON_PATHS[name] || ""}</svg>`;
  }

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

  function fmtNum(value) {
    const n = Number(value);
    return Number.isFinite(n) ? n.toLocaleString("zh-CN") : "0";
  }

  function parseDate(value) {
    if (value === null || value === undefined || value === "") return null;
    if (value instanceof Date) return isNaN(value.getTime()) ? null : value;
    if (typeof value === "number") {
      const ms = value < 1e12 ? value * 1000 : value;
      const d = new Date(ms);
      return isNaN(d.getTime()) ? null : d;
    }
    let s = String(value).trim();
    if (!s) return null;
    // Backend stores naive UTC ISO strings ("2026-12-27T05:20:00"); treat them as UTC,
    // otherwise the admin page would display them 8 hours off in Asia/Shanghai.
    if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?$/.test(s)) {
      s = s.replace(" ", "T") + "Z";
    }
    const d = new Date(s);
    return isNaN(d.getTime()) ? null : d;
  }

  function fmtDateTime(value) {
    const d = parseDate(value);
    if (!d) return "";
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtTimeOfDay(date) {
    const d = date instanceof Date ? date : new Date(date);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function fmtOr(value, fallback = "—") {
    if (value === null || value === undefined || value === "") return fallback;
    return String(value);
  }

  function fmtExpiry(value) {
    if (value === null || value === undefined || value === "") return "永不过期 / 未设置";
    return fmtDateTime(value) || String(value);
  }

  const FLAG_LABELS = {
    local_admin: "本地管理员",
    shared_ip: "共享 IP 注册",
    device_reused_history: "设备曾重复注册",
    invite: "邀请注册",
    invite_signup: "邀请注册",
    guest: "游客",
  };

  function flagChips(flags) {
    let keys = [];
    if (Array.isArray(flags)) {
      keys = flags.map((x) => String(x));
    } else if (flags && typeof flags === "object") {
      keys = Object.entries(flags)
        .filter(([, v]) => v === true || (typeof v === "number" && v !== 0) || (typeof v === "string" && v !== ""))
        .map(([k]) => k);
    } else if (typeof flags === "string" && flags.trim()) {
      keys = [flags.trim()];
    }
    keys = keys.filter(Boolean);
    if (!keys.length) return `<span class="muted-cell">—</span>`;
    return `<div class="flag-list">${keys.map((k) => `<span class="flag-chip">${esc(FLAG_LABELS[k] || k)}</span>`).join("")}</div>`;
  }

  /* ------------------------------------------------------------------------
     Banners
     ------------------------------------------------------------------------ */

  function hideFlash() {
    if (!els.flash) return;
    clearTimeout(state.flashTimer);
    state.flashTimer = null;
    els.flash.classList.add("hidden");
    els.flash.innerHTML = "";
  }

  function showFlash(message) {
    if (!els.flash) return;
    clearTimeout(state.flashTimer);
    els.flash.innerHTML = `${icon("check", 16)}<span>${esc(message)}</span>`;
    els.flash.classList.remove("hidden");
    state.flashTimer = setTimeout(hideFlash, 4800);
  }

  function hideError() {
    if (!els.error) return;
    els.error.classList.add("hidden");
    els.error.innerHTML = "";
  }

  function showError(message) {
    if (!els.error) return;
    els.error.innerHTML = `${icon("alertTriangle", 16)}<span>${esc(message || "操作失败，请重试")}</span><button type="button" class="admin-banner-close" data-admin-action="dismiss-error" aria-label="关闭错误提示">${icon("x", 16)}</button>`;
    els.error.classList.remove("hidden");
  }

  /* ------------------------------------------------------------------------
     Network helpers
     ------------------------------------------------------------------------ */

  async function apiFetch(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const hasBody = Object.prototype.hasOwnProperty.call(options, "body") && options.body !== undefined;
    let res;
    try {
      res = await fetch(url, {
        method,
        credentials: "same-origin",
        cache: "no-store",
        headers: hasBody ? { "Content-Type": "application/json" } : undefined,
        body: hasBody ? JSON.stringify(options.body) : undefined,
      });
    } catch (cause) {
      const err = new Error("网络连接失败，请确认服务已启动后重试");
      err.status = 0;
      err.cause = cause;
      throw err;
    }
    let raw = "";
    try {
      raw = await res.text();
    } catch {}
    let payload = null;
    if (raw) {
      try {
        payload = JSON.parse(raw);
      } catch {
        payload = null;
      }
    }
    if (!res.ok) {
      let detail = "";
      if (payload && payload.detail !== undefined) {
        detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
      }
      if (!detail) detail = raw && !payload ? raw.slice(0, 300) : "";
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

  function errMsg(err) {
    let msg = err && err.message ? String(err.message) : "操作失败，请重试";
    const n = Number(err && err.retryAfter);
    if (err && err.retryAfter !== undefined && Number.isFinite(n) && n > 0 && !/秒/.test(msg)) {
      msg += `（约 ${Math.ceil(n)} 秒后可重试）`;
    }
    return msg;
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch {}
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-1000px";
      ta.style.left = "-1000px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      let ok = false;
      try {
        ok = document.execCommand("copy");
      } catch {
        ok = false;
      }
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }

  /* ------------------------------------------------------------------------
     Denied / load-error state builders
     ------------------------------------------------------------------------ */

  function deniedForSession(session) {
    const acc = (session && session.account) || {};
    if (!session || !session.authenticated) {
      return {
        kind: "unauthenticated",
        title: "请先登录管理员账号",
        message: "管理台仅对管理员开放。请先在 iTALK 使用管理员账号登录并完成验证，再打开本页。",
        detail: "",
      };
    }
    if (acc.status === "pending_review") {
      return {
        kind: "pending",
        title: "账号尚在审核中",
        message: "当前账号还在试用名额审核中，审核通过后才能访问管理台。请先回到应用查看审核状态。",
        detail: "",
      };
    }
    if (acc.status && acc.status !== "active") {
      return {
        kind: "forbidden",
        title: "账号暂不可用",
        message: "当前账号已被停用或不可用，无法访问管理台。",
        detail: "",
      };
    }
    const name = acc.email || acc.username || "当前账号";
    return {
      kind: "forbidden",
      title: "无权限访问管理台",
      message: `当前登录账号 ${name} 不是管理员，无法查看或操作管理台数据。如需管理权限，请联系管理员。`,
      detail: "仅管理员可以访问该接口。",
    };
  }

  function deniedForError(err) {
    if (!err) return null;
    if (err.status === 401) {
      return {
        kind: "unauthenticated",
        title: "请先登录管理员账号",
        message: "登录状态已失效，请重新登录后再打开管理台。",
        detail: err.message || "",
      };
    }
    if (err.status === 403) {
      return {
        kind: "forbidden",
        title: "无权限访问管理台",
        message: "当前账号没有管理员权限，无法查看或操作管理台数据。",
        detail: err.message || "",
      };
    }
    return null;
  }

  function renderAccountChip() {
    if (!els.account) return;
    const session = state.session;
    const acc = session && session.authenticated && session.account ? session.account : null;
    if (!acc) {
      els.account.textContent = session ? "未登录" : "";
      return;
    }
    const isAdmin = acc.role === "admin";
    els.account.innerHTML = `<span class="admin-account-email">${esc(acc.email || acc.username || "已登录")}</span><span class="admin-account-role ${isAdmin ? "is-admin" : ""}">${isAdmin ? "管理员" : "成员"}</span>`;
  }

  function renderLoading() {
    state.view = "loading";
    renderAccountChip();
    if (!els.app) return;
    els.app.setAttribute("aria-busy", "true");
    els.app.innerHTML = `
      <div class="admin-loading" role="status" aria-live="polite">
        <div class="spinner" aria-hidden="true"></div>
        <p>正在加载管理台…</p>
      </div>`;
  }

  function renderLoadError(message) {
    state.view = "error";
    state.error = String(message || "加载失败");
    renderAccountChip();
    if (!els.app) return;
    els.app.setAttribute("aria-busy", "false");
    els.app.innerHTML = `
      <section class="admin-denied" role="alert" aria-live="assertive">
        <span class="admin-denied-icon" aria-hidden="true">${icon("alertTriangle", 30)}</span>
        <p class="admin-eyebrow">连接失败</p>
        <h1 class="admin-title">管理台加载失败</h1>
        <p class="admin-sub">无法从服务端读取管理台数据。请确认本地服务已启动，然后重试。</p>
        <p class="admin-denied-detail">${esc(state.error)}</p>
        <div class="admin-denied-actions">
          <button type="button" class="btn is-primary" data-admin-action="recheck">${icon("refresh", 16)} 重新加载</button>
          <a class="btn is-ghost" href="/">返回应用</a>
        </div>
      </section>`;
    try {
      window.scrollTo(0, 0);
    } catch {}
  }

  function renderDenied(denied) {
    if (denied) state.denied = denied;
    const d =
      state.denied || {
        kind: "forbidden",
        title: "无权限访问管理台",
        message: "当前账号无法访问管理台。",
        detail: "",
      };
    state.view = "denied";
    renderAccountChip();
    if (!els.app) return;
    els.app.setAttribute("aria-busy", "false");

    const actions = [];
    if (d.kind === "unauthenticated") {
      actions.push(`<a class="btn is-primary" href="/">前往登录</a>`);
      actions.push(`<button type="button" class="btn is-ghost" data-admin-action="recheck">${icon("refresh", 16)} 重新检查</button>`);
    } else if (d.kind === "forbidden" || d.kind === "pending") {
      actions.push(`<a class="btn is-primary" href="/">返回应用</a>`);
      actions.push(`<button type="button" class="btn is-ghost" data-admin-action="recheck">${icon("refresh", 16)} 重新检查</button>`);
      if (state.session && state.session.authenticated && state.session.account) {
        actions.push(
          `<button type="button" class="btn is-danger" data-admin-action="logout-nonadmin">${icon("logout", 16)} 退出当前账号</button>`
        );
      }
    } else {
      actions.push(`<button type="button" class="btn is-primary" data-admin-action="recheck">${icon("refresh", 16)} 重新检查</button>`);
      actions.push(`<a class="btn is-ghost" href="/">返回应用</a>`);
    }

    els.app.innerHTML = `
      <section class="admin-denied" role="alert" aria-live="assertive">
        <span class="admin-denied-icon" aria-hidden="true">${icon("lock", 30)}</span>
        <p class="admin-eyebrow">访问受限</p>
        <h1 class="admin-title">${esc(d.title)}</h1>
        <p class="admin-sub">${esc(d.message)}</p>
        ${d.detail ? `<p class="admin-denied-detail">服务端提示：${esc(d.detail)}</p>` : ""}
        <div class="admin-denied-actions">${actions.join("")}</div>
      </section>`;
    try {
      window.scrollTo(0, 0);
    } catch {}
  }

  /* ------------------------------------------------------------------------
     Admin view rendering
     ------------------------------------------------------------------------ */

  function statusBadge(status) {
    const map = {
      active: ["正常", "is-ok"],
      pending_review: ["待审核", "is-warn"],
      disabled: ["已停用", "is-danger"],
    };
    const entry = map[status] || [status || "未知", "is-muted"];
    return `<span class="badge ${entry[1]}">${esc(entry[0])}</span>`;
  }

  function roleBadge(role) {
    return role === "admin" ? `<span class="badge is-admin">管理员</span>` : `<span class="badge is-muted">成员</span>`;
  }

  function statTile(label, value, unit = "") {
    const text = String(value);
    return `
      <div class="stat-tile">
        <span class="stat-label">${esc(label)}</span>
        <span class="stat-value ${text.length > 8 ? "is-small" : ""} tabular">${esc(text)}</span>
        ${unit ? `<span class="stat-unit">${esc(unit)}</span>` : ""}
      </div>`;
  }

  function trialCardHtml(overview, pendingCount) {
    const trial = overview.trial || {};
    const limitNum = Number(trial.seat_limit);
    const limit = Number.isFinite(limitNum) ? Math.max(0, limitNum) : 20;
    const takenNum = Number(trial.seats_taken);
    const taken = Math.max(0, Math.min(limit, Number.isFinite(takenNum) ? takenNum : 0));
    const remainingNum = Number(trial.seats_remaining);
    const remaining = Math.max(0, Number.isFinite(remainingNum) ? remainingNum : limit - taken);
    const open = !!trial.signup_open;
    const seatsFull = remaining <= 0;
    const pct = limit > 0 ? Math.min(100, Math.round((taken / limit) * 100)) : 0;
    const expiryRaw = trial.invite_expires_at !== undefined ? trial.invite_expires_at : overview.invite_expires_at;
    const expiryText = fmtExpiry(expiryRaw);
    const toggleLabel = open ? "报名开放中" : "报名已关闭";
    const note = seatsFull
      ? "当前席位已满，释放席位后才能开放报名。"
      : open
        ? "报名开放中：新用户可凭有效邀请码提交申请。"
        : "报名已关闭：新用户暂不能提交注册申请，可随时重新开启。";
    return `
      <section class="admin-card" aria-labelledby="card-trial-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-trial-title">试用名额</h2>
            <p class="admin-card-sub">20 个试用席位 · 管理员账号不占席位</p>
          </div>
          <span class="badge ${open ? "is-ok" : "is-muted"}">${open ? "当前可报名" : "当前不可报名"}</span>
        </div>
        <div class="seat-summary">
          <div class="seat-numbers">
            <strong>${taken}</strong>
            <span class="seat-total">/ ${limit}</span>
            <span class="seat-total-label">已占用</span>
            <span class="seat-remaining">剩余 ${remaining}</span>
          </div>
          <div class="seat-track" role="progressbar" aria-label="试用席位占用" aria-valuemin="0" aria-valuemax="${limit}" aria-valuenow="${taken}">
            <div class="seat-fill" style="width:${pct}%"></div>
          </div>
        </div>
        <div class="trial-controls">
          <div class="trial-control-row">
            <div>
              <strong>开放报名</strong>
              <span>关闭后新用户无法提交注册申请，已登录用户不受影响。</span>
            </div>
            <button
              type="button"
              class="toggle-btn"
              role="switch"
              aria-checked="${open ? "true" : "false"}"
              aria-label="开放报名开关"
              data-admin-action="toggle-signup"
              ${seatsFull ? "disabled" : ""}
            >
              <span class="toggle-track" aria-hidden="true"><span class="toggle-knob"></span></span>
              <span>${toggleLabel}</span>
            </button>
          </div>
          <p class="admin-note">${esc(note)}</p>
        </div>
        <div class="trial-facts">
          <div class="fact"><span>待审核申请</span><strong>${pendingCount}</strong></div>
          <div class="fact"><span>当前邀请码过期时间</span><strong>${esc(expiryText)}</strong></div>
        </div>
      </section>`;
  }

  function usageCardHtml(overview) {
    const usage = overview.usage_today || {};
    const started = Number(usage.analyses_started) || 0;
    const completed = Number(usage.analyses_completed) || 0;
    const rate = started > 0 ? `${Math.round((completed / started) * 100)}%` : "—";
    return `
      <section class="admin-card" aria-labelledby="card-usage-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-usage-title">今日用量</h2>
            <p class="admin-card-sub">统计日 ${esc(fmtOr(usage.day, "—"))}（Asia/Shanghai）</p>
          </div>
          <span class="badge is-muted">LLM 预算</span>
        </div>
        <div class="stat-grid">
          ${statTile("分析开始", fmtNum(usage.analyses_started), "次")}
          ${statTile("分析完成", fmtNum(usage.analyses_completed), "次")}
          ${statTile("完成率", rate, "完成 / 开始")}
          ${statTile("模型调用", fmtNum(usage.model_calls), "次")}
          ${statTile("Prompt Tokens", fmtNum(usage.prompt_tokens), "tokens")}
          ${statTile("Completion Tokens", fmtNum(usage.completion_tokens), "tokens")}
        </div>
        <p class="admin-note">用量数据由服务端按自然日汇总；达到每日预算后新分析请求会被拒绝，并于次日恢复。</p>
      </section>`;
  }

  function inviteRevealHtml() {
    const reveal = state.inviteReveal;
    if (!reveal || !reveal.code) {
      return `
        <div class="invite-empty">
          ${icon("key", 17)}
          <span>尚未在本页生成新邀请码。已有的邀请码不会明文回显；如需向试用者发放，请填写有效天数后轮换生成。</span>
        </div>`;
    }
    return `
      <div class="invite-reveal" id="invite-reveal" role="status" aria-live="polite">
        <div class="invite-reveal-head">${icon("check", 17)} 新邀请码已生成（明文只在本次显示）</div>
        <div class="invite-code-row">
          <code class="invite-code" id="invite-code-text">${esc(reveal.code)}</code>
          <button type="button" class="btn is-primary" data-admin-action="copy-invite" id="btn-copy-invite">${icon("copy", 16)} 复制邀请码</button>
        </div>
        <p class="invite-reveal-note">过期时间：${esc(fmtExpiry(reveal.expiresAt))}。刷新页面或离开后不会再次显示，请现在复制发送给试用者。</p>
      </div>`;
  }

  function inviteCardHtml(overview) {
    const trial = overview.trial || {};
    const expiryRaw = trial.invite_expires_at !== undefined ? trial.invite_expires_at : overview.invite_expires_at;
    return `
      <section class="admin-card" id="invite-card" aria-labelledby="card-invite-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-invite-title">邀请码</h2>
            <p class="admin-card-sub">新邀请码明文只显示一次，请立即复制发送给试用者。</p>
          </div>
        </div>
        ${inviteRevealHtml()}
        <form id="invite-form" class="invite-form" novalidate>
          <label class="admin-field" for="invite-days">
            <span>有效天数</span>
            <input
              id="invite-days"
              name="expires_in_days"
              class="admin-input"
              type="number"
              inputmode="numeric"
              min="1"
              max="365"
              step="1"
              placeholder="留空 = 永不过期"
              aria-describedby="invite-days-hint"
            />
          </label>
          <button type="submit" class="btn is-primary" id="btn-invite-rotate">${icon("key", 16)} 生成 / 轮换邀请码</button>
        </form>
        <p class="admin-note" id="invite-days-hint">有效天数可填 1–365；留空表示永不过期。轮换后旧邀请码立即失效。当前邀请码过期时间：${esc(fmtExpiry(expiryRaw))}。</p>
      </section>`;
  }

  function pendingCardHtml(pendingItems, pendingCount) {
    let body;
    if (pendingItems.length) {
      body = `<ul class="pending-list">${pendingItems
        .map((a) => {
          const email = a.email || a.username || String(a.id);
          const id = esc(String(a.id));
          const meta = [
            a.username && a.username !== email ? String(a.username) : "",
            `提交于 ${fmtOr(fmtDateTime(a.created_at), "—")}`,
            a.seat_no !== null && a.seat_no !== undefined ? `席位 #${a.seat_no}` : "",
          ]
            .filter(Boolean)
            .join(" · ");
          return `
            <li class="pending-item">
              <div class="pending-main">
                <strong>${esc(email)}</strong>
                <span>${esc(meta)}</span>
              </div>
              <div class="row-actions">
                <button type="button" class="btn is-sm is-approve" data-admin-action="approve" data-account-id="${id}" aria-label="通过 ${esc(email)} 的试用申请">${icon("check", 15)} 通过</button>
                <button type="button" class="btn is-sm is-danger" data-admin-action="reject" data-account-id="${id}" aria-label="拒绝 ${esc(email)} 的试用申请">${icon("x", 15)} 拒绝</button>
              </div>
            </li>`;
        })
        .join("")}</ul>`;
    } else {
      body = `
        <div class="admin-empty">
          ${icon("check", 24)}
          <span>${pendingCount > 0 ? "待审核数量与列表不一致，请点击「刷新数据」重试。" : "暂无待审核申请。新的申请会出现在这里，审批后立即生效。"}</span>
        </div>`;
    }
    return `
      <section class="admin-card" aria-labelledby="card-pending-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-pending-title">待审核队列</h2>
            <p class="admin-card-sub">按提交时间从早到晚排列；通过后账号即可登录。</p>
          </div>
          <span class="badge ${pendingItems.length ? "is-warn" : "is-muted"}">${pendingItems.length ? `${pendingItems.length} 条待处理` : "已清空"}</span>
        </div>
        ${body}
      </section>`;
  }

  function accountActionsHtml(account, selfId) {
    if (String(account.id) === String(selfId)) {
      return `<span class="self-chip">当前登录账号</span>`;
    }
    const id = esc(String(account.id));
    const email = account.email || account.username || String(account.id);
    const actions = [];
    if (account.status === "pending_review") {
      actions.push(
        `<button type="button" class="btn is-xs is-primary" data-admin-action="approve" data-account-id="${id}" aria-label="通过 ${esc(email)} 的试用申请">通过</button>`
      );
      actions.push(
        `<button type="button" class="btn is-xs is-danger" data-admin-action="reject" data-account-id="${id}" aria-label="拒绝 ${esc(email)} 的试用申请">拒绝</button>`
      );
    } else if (account.status === "disabled") {
      if (account.role !== "admin") {
        actions.push(
          `<button type="button" class="btn is-xs is-approve" data-admin-action="enable" data-account-id="${id}" aria-label="启用 ${esc(email)}">启用</button>`
        );
      }
      actions.push(
        `<button type="button" class="btn is-xs is-ghost" data-admin-action="revoke" data-account-id="${id}" aria-label="撤销 ${esc(email)} 的全部登录会话">撤销会话</button>`
      );
    } else {
      if (account.role !== "admin") {
        actions.push(
          `<button type="button" class="btn is-xs is-danger" data-admin-action="disable" data-account-id="${id}" aria-label="停用 ${esc(email)}">停用</button>`
        );
      }
      actions.push(
        `<button type="button" class="btn is-xs is-ghost" data-admin-action="revoke" data-account-id="${id}" aria-label="撤销 ${esc(email)} 的全部登录会话">撤销会话</button>`
      );
    }
    return `<div class="row-actions">${actions.join("") || '<span class="muted-cell">—</span>'}</div>`;
  }

  function accountsCardHtml(overview, accounts, selfId) {
    const rows = accounts
      .map((a) => {
        const email = a.email || a.username || String(a.id);
        const username = a.username && a.username !== email ? a.username : "";
        const seatText =
          a.seat_no === null || a.seat_no === undefined || a.seat_no === "" ? "—" : `#${esc(String(a.seat_no))}`;
        const created = fmtDateTime(a.created_at) || "—";
        const lastLogin = a.last_login_at ? fmtDateTime(a.last_login_at) || "—" : "从未登录";
        return `
          <tr>
            <td>
              <div class="account-cell">
                <strong>${esc(email)}</strong>
                ${username ? `<span>${esc(username)}</span>` : ""}
              </div>
            </td>
            <td>${roleBadge(a.role)}</td>
            <td>${statusBadge(a.status)}</td>
            <td class="tabular">${seatText}</td>
            <td>${flagChips(a.flags)}</td>
            <td class="nowrap tabular">${esc(created)}</td>
            <td class="nowrap tabular">${esc(lastLogin)}</td>
            <td class="ops-cell">${accountActionsHtml(a, selfId)}</td>
          </tr>`;
      })
      .join("");
    return `
      <section class="admin-card" aria-labelledby="card-accounts-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-accounts-title">账号列表</h2>
            <p class="admin-card-sub">共 ${accounts.length} 个账号 · 管理员账号不可停用 · 停用/拒绝会释放席位并撤销会话</p>
          </div>
          <span class="badge is-muted">${icon("users", 13)} ${accounts.length} 个</span>
        </div>
        <div class="table-scroll" role="region" aria-label="账号列表，可横向滚动" tabindex="0">
          <table class="admin-table">
            <caption class="sr-only">全部 iTALK 账号（邮箱、角色、状态、席位、标记、创建时间、最近登录与操作）</caption>
            <thead>
              <tr>
                <th scope="col">账号</th>
                <th scope="col">角色</th>
                <th scope="col">状态</th>
                <th scope="col">席位</th>
                <th scope="col">标记</th>
                <th scope="col">创建时间</th>
                <th scope="col">最近登录</th>
                <th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>${rows || `<tr><td colspan="8"><div class="admin-empty">${icon("users", 22)}<span>暂无账号数据。</span></div></td></tr>`}</tbody>
          </table>
        </div>
      </section>`;
  }

  function asrCardHtml(overview) {
    const asr = overview.asr || {};
    const selected = asr.selected_engine === "stepfun" ? "stepfun" : "omni";
    const isStepfun = selected === "stepfun";
    const stepReady = !!asr.stepfun_configured;
    const omniReady = !!asr.omni_configured;
    const stepModel = asr.stepfun_model || "stepaudio-2.5-asr";
    const omniModel = asr.omni_model || "qwen3.8-omni-flash";
    const activeLabel = isStepfun ? stepModel : omniModel;
    const nextEngine = isStepfun ? "omni" : "stepfun";
    const disableToggle = nextEngine === "stepfun" && !stepReady;
    return `
      <section class="admin-card" aria-labelledby="card-asr-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-asr-title">ASR 语音转写引擎</h2>
            <p class="admin-card-sub">当前生效：<code>${esc(activeLabel)}</code> · 切换立即生效（无需重启）</p>
          </div>
          <span class="badge ${isStepfun ? "is-active" : "is-muted"}">${isStepfun ? "StepFun" : "Qwen-Omni"}</span>
        </div>
        <div class="trial-control-row">
          <div>
            <strong>${isStepfun ? "已启用 stepaudio-2.5-asr" : "已启用 qwen3.8-omni-flash"}</strong>
            <div class="muted-cell">${
              isStepfun
                ? "专用极速转写（同步 /v1/audio/transcriptions），失败时自动回退至 Qwen-Omni"
                : "多模态直通转写 + 原生听觉评价（耗时较长）"
            }</div>
          </div>
          <button
            type="button"
            class="toggle-btn"
            role="switch"
            aria-checked="${isStepfun ? "true" : "false"}"
            aria-label="切换 ASR 模型为 stepaudio-2.5-asr"
            data-admin-action="toggle-asr"
            data-asr-next="${nextEngine}"
            ${disableToggle ? "disabled" : ""}
          >
            <span>${isStepfun ? "StepFun" : "Omni"}</span>
            <span class="toggle-track" aria-hidden="true"><span class="toggle-knob"></span></span>
          </button>
        </div>
        <div class="fact-list" style="margin-top:12px;">
          <div class="fact"><span>${esc(stepModel)} 密钥（ASR_API_KEY）</span><strong>${stepReady ? "已配置" : "未配置"}</strong></div>
          <div class="fact"><span>${esc(omniModel)} 密钥（OMNI_API_KEY）</span><strong>${omniReady ? "已配置" : "未配置"}</strong></div>
        </div>
        ${
          !stepReady
            ? `<p class="admin-note">请在服务端环境变量添加 <code>ASR_API_KEY</code>（可选 <code>ASR_BASE_URL</code> / <code>ASR_MODEL</code>）并重新部署，随后即可打开此开关切换至 <code>${esc(stepModel)}</code>。</p>`
            : `<p class="admin-note">启用 <code>${esc(stepModel)}</code> 时默认跳过慢速 OMNI 二次听觉上传，评分仅依赖 StepFun 转写 + 本地 DSP + TEXT 模型（如需叠加 OMNI 听觉诊断可设环境变量 <code>ITALK_OMNI_VOCAL_DIAG=1</code>）。</p>`
        }
        <div class="trial-control-row" style="margin-top:12px;">
          <div>
            <strong>境外服务器 → 上游模型网络测速</strong>
            <div class="muted-cell">从当前服务端发出 160KB 静音 WAV，拆解 TCP / TLS / 上传速率 / TTFB</div>
          </div>
          <button type="button" class="btn is-ghost" data-admin-action="network-probe" ${state.probing ? "disabled" : ""}>
            ${icon("refresh", 15)} ${state.probing ? "测速中…" : "运行测速探针"}
          </button>
        </div>
        ${
          Array.isArray(state.probeResults) && state.probeResults.length
            ? `<div class="table-wrap" style="margin-top:12px;">
                <table class="admin-table">
                  <thead>
                    <tr>
                      <th>目标</th>
                      <th>状态</th>
                      <th>大小</th>
                      <th>TCP/TLS</th>
                      <th>上传 (KB/s)</th>
                      <th>TTFB</th>
                      <th>总耗时</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${state.probeResults
                      .map(
                        (p) => `
                      <tr>
                        <td><code>${esc(p.target)}</code></td>
                        <td><span class="badge ${p.ok ? "is-active" : "is-disabled"}">${p.http_status ? `HTTP ${esc(p.http_status)}` : "失败"}</span>${p.error ? `<div class="muted-cell">${esc(String(p.error).slice(0, 72))}</div>` : ""}</td>
                        <td class="tabular">${esc(p.upload_kb)}KB</td>
                        <td class="muted-cell tabular">${esc(p.tcp_ms)}/${esc(p.tls_ms)}ms</td>
                        <td class="tabular">${esc(p.upload_ms)}ms${p.upload_kbps != null ? `<div class="muted-cell">${esc(p.upload_kbps)} KB/s</div>` : ""}</td>
                        <td class="tabular">${esc(p.ttfb_ms)}ms</td>
                        <td class="tabular"><strong>${esc(p.total_ms)}ms</strong></td>
                      </tr>`
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>`
            : ""
        }
      </section>`;
  }

  function logsCardHtml(logs) {
    const items = Array.isArray(logs) ? logs : [];
    const fmtMs = (v) => {
      const n = Number(v) || 0;
      if (n <= 0) return "—";
      return n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${n}ms`;
    };
    const rows = items
      .map((l) => {
        const st = String(l.status || "ok");
        const badgeCls = st === "ok" ? "is-active" : st === "timeout" ? "is-pending" : "is-disabled";
        const stLabel = st === "ok" ? "成功" : st === "timeout" ? "超时" : "异常";
        const retryTag = l.asr_retried ? ` · 重试(${esc(l.asr_retry_mode || "yes")})` : "";
        const engineTag = l.asr_engine ? `<div class="muted-cell"><code>${esc(l.asr_engine)}</code></div>` : "";
        const fullMsg = String(l.error_msg || "");
        const detailLine = l.error_code
          ? `<div class="muted-cell" title="${esc(fullMsg)}">${esc(l.error_code)}${fullMsg ? `: ${esc(fullMsg.slice(0, 240))}` : ""}</div>`
          : l.error_msg
            ? `<div class="muted-cell" title="${esc(fullMsg)}">${esc(fullMsg.slice(0, 240))}</div>`
            : "";
        return `
          <tr>
            <td class="muted-cell">${esc(fmtDateTime(l.created_at) || "—")}<div><code>${esc(l.trace_id || "—")}</code></div></td>
            <td><strong>${esc(l.task_type || "—")}</strong> / ${esc(l.mode_code || "—")}<div class="muted-cell">${esc(l.audio_duration_s || 0)}s${retryTag}</div>${engineTag}</td>
            <td><span class="badge ${badgeCls}">${stLabel}</span>${detailLine}</td>
            <td class="tabular">${fmtMs(l.total_ms)}</td>
            <td class="muted-cell tabular">DSP ${fmtMs(l.dsp_ms)} · ASR ${fmtMs(l.asr_ms)}${l.asr_retry_ms > 0 ? `(+${fmtMs(l.asr_retry_ms)})` : ""} · TEXT ${fmtMs(l.text_ms)} · 切片 ${fmtMs(l.clip_ms)} · DB ${fmtMs(l.db_ms)}</td>
            <td class="muted-cell tabular">ASR ${Number(l.asr_reasoning_tokens) || 0} / TEXT ${Number(l.text_reasoning_tokens) || 0}</td>
          </tr>`;
      })
      .join("");
    return `
      <section class="admin-card" aria-labelledby="card-logs-title">
        <div class="admin-card-head">
          <div>
            <h2 class="admin-card-title" id="card-logs-title">近期评分耗时与异常日志</h2>
            <p class="admin-card-sub">最近 ${items.length} 条记录 · 不含密钥、原音或完整逐字稿</p>
          </div>
          <span class="badge is-muted">可观测</span>
        </div>
        <div class="table-wrap">
          <table class="admin-table">
            <thead>
              <tr>
                <th>时间 / Trace</th>
                <th>任务</th>
                <th>状态</th>
                <th>总耗时</th>
                <th>分阶段耗时</th>
                <th>思考 Tokens</th>
              </tr>
            </thead>
            <tbody>${rows || `<tr><td colspan="6"><div class="admin-empty">${icon("chart", 20)}<span>暂无评分日志。</span></div></td></tr>`}</tbody>
          </table>
        </div>
      </section>`;
  }

  function renderAdmin() {
    const overview = state.overview || {};
    const accounts = Array.isArray(overview.accounts) ? overview.accounts : [];
    const pendingCountRaw = Number(overview.pending_count);
    const pendingCount = Number.isFinite(pendingCountRaw) ? pendingCountRaw : 0;
    const pending = accounts
      .filter((a) => a && a.status === "pending_review")
      .slice()
      .sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
    const selfId = state.session && state.session.account ? String(state.session.account.id) : "";
    const updated = state.lastLoadedAt ? fmtTimeOfDay(state.lastLoadedAt) : "—";

    state.view = "admin";
    renderAccountChip();
    if (!els.app) return;
    els.app.setAttribute("aria-busy", "false");
    els.app.innerHTML = `
      <div class="admin-pagehead">
        <div>
          <p class="admin-eyebrow">运营与名额</p>
          <h1 class="admin-title">管理台</h1>
          <p class="admin-sub">审批试用申请、轮换邀请码、管理账号与查看今日 LLM 用量。所有变更立即生效并写入服务端审计日志。</p>
        </div>
        <div class="admin-pagehead-actions">
          <span class="admin-updated">最后更新 ${esc(updated)}</span>
          <button type="button" class="btn is-ghost" id="btn-admin-refresh" data-admin-action="refresh">${icon("refresh", 16)} 刷新数据</button>
        </div>
      </div>

      <div class="admin-grid-2">
        ${trialCardHtml(overview, pendingCount)}
        ${usageCardHtml(overview)}
      </div>

      ${asrCardHtml(overview)}

      <div class="admin-grid-2">
        ${inviteCardHtml(overview)}
        ${pendingCardHtml(pending, pendingCount)}
      </div>

      ${accountsCardHtml(overview, accounts, selfId)}

      ${logsCardHtml(state.logs)}

      <p class="admin-footer">即席 iTALK 管理台 · 仅管理员可访问 · 邀请码明文不落盘、不回显 · 敏感操作请谨慎确认</p>`;

    if (state.scrollToInvite) {
      state.scrollToInvite = false;
      requestAnimationFrame(() => {
        const el = document.getElementById("invite-reveal");
        if (el && typeof el.scrollIntoView === "function") {
          try {
            el.scrollIntoView({ behavior: "smooth", block: "center" });
          } catch {}
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
     Load / refresh / actions
     ------------------------------------------------------------------------ */

  function setRefreshBusy(busy) {
    const btn = document.getElementById("btn-admin-refresh");
    if (!btn) return;
    btn.disabled = !!busy;
    btn.innerHTML = busy ? `${icon("refresh", 16)} 刷新中…` : `${icon("refresh", 16)} 刷新数据`;
  }

  async function initialLoad() {
    if (state.busy) return;
    state.busy = true;
    state.inviteReveal = null;
    state.scrollToInvite = false;
    state.denied = null;
    hideError();
    hideFlash();
    renderLoading();
    let session;
    try {
      session = await apiFetch("/api/auth/session");
    } catch (err) {
      state.busy = false;
      const denied = deniedForError(err);
      if (denied) renderDenied(denied);
      else renderLoadError(errMsg(err));
      return;
    }
    state.session = session;
    renderAccountChip();
    if (!session.authenticated) {
      state.busy = false;
      renderDenied(deniedForSession(session));
      return;
    }
    const acc = session.account || {};
    const isAdmin = !!(session.is_admin || acc.role === "admin");
    if (!isAdmin || (acc.status && acc.status !== "active")) {
      state.busy = false;
      renderDenied(deniedForSession(session));
      return;
    }
    let overview;
    try {
      overview = await apiFetch("/api/admin/overview");
    } catch (err) {
      state.busy = false;
      const denied = deniedForError(err);
      if (denied) renderDenied(denied);
      else renderLoadError(errMsg(err));
      return;
    }
    state.overview = overview;
    try {
      const logRes = await apiFetch("/api/admin/logs?limit=30");
      state.logs = Array.isArray(logRes.logs) ? logRes.logs : [];
    } catch {
      state.logs = [];
    }
    state.lastLoadedAt = new Date();
    state.busy = false;
    renderAdmin();
  }

  async function refreshData() {
    if (state.busy) return;
    state.busy = true;
    hideError();
    setRefreshBusy(true);
    try {
      const [overview, logRes] = await Promise.all([
        apiFetch("/api/admin/overview"),
        apiFetch("/api/admin/logs?limit=30").catch(() => ({ logs: [] })),
      ]);
      state.overview = overview;
      state.logs = Array.isArray(logRes.logs) ? logRes.logs : [];
      state.lastLoadedAt = new Date();
      state.busy = false;
      renderAdmin();
    } catch (err) {
      state.busy = false;
      setRefreshBusy(false);
      const denied = deniedForError(err);
      if (denied) {
        renderDenied(denied);
        return;
      }
      showError(errMsg(err));
    }
  }

  async function refreshOverviewInPlace() {
    try {
      const overview = await apiFetch("/api/admin/overview");
      state.overview = overview;
      state.lastLoadedAt = new Date();
      renderAdmin();
      return true;
    } catch (err) {
      const denied = deniedForError(err);
      if (denied) {
        renderDenied(denied);
        return false;
      }
      throw err;
    }
  }

  /**
   * POST an admin mutation, refresh overview, and show a flash message.
   * A failed refresh after a successful mutation is reported distinctly.
   */
  async function runAdminAction(opts) {
    if (state.busy) return false;
    if (opts.confirmText) {
      let ok = false;
      try {
        ok = window.confirm(opts.confirmText);
      } catch {
        ok = false;
      }
      if (!ok) return false;
    }
    state.busy = true;
    hideError();
    let succeeded = false;
    let res = null;
    try {
      res = await apiFetch(opts.url, { method: "POST", body: opts.body });
      succeeded = true;
      if (typeof opts.onSuccess === "function") opts.onSuccess(res);
      if (opts.refresh !== false) {
        const refreshed = await refreshOverviewInPlace();
        if (!refreshed) return false;
      }
      const text = typeof opts.successText === "function" ? opts.successText(res) : opts.successText;
      if (text) showFlash(text);
      return true;
    } catch (err) {
      const denied = deniedForError(err);
      if (denied) {
        renderDenied(denied);
        return false;
      }
      if (succeeded) {
        // Mutation applied but overview refresh failed — keep local UI honest.
        try {
          renderAdmin();
        } catch {}
        showError(`操作已生效，但刷新数据失败：${errMsg(err)}。请点击「刷新数据」查看最新状态。`);
      } else {
        showError(errMsg(err));
      }
      return false;
    } finally {
      state.busy = false;
    }
  }

  function findAccount(id) {
    const accounts = (state.overview && state.overview.accounts) || [];
    return accounts.find((a) => a && String(a.id) === String(id)) || null;
  }

  const ACCOUNT_ACTIONS = {
    approve: {
      path: "approve",
      confirm: (email) => `确认通过 ${email} 的试用申请？通过后对方即可登录使用。`,
      success: (email) => `已通过 ${email} 的试用申请`,
    },
    reject: {
      path: "reject",
      confirm: (email) => `确认拒绝 ${email} 的试用申请？拒绝后该账号会被停用并释放席位。`,
      success: (email) => `已拒绝 ${email} 的试用申请`,
    },
    disable: {
      path: "disable",
      confirm: (email) => `确定停用 ${email} 吗？停用后该账号会被退出登录并释放试用席位。`,
      success: (email) => `已停用 ${email}`,
    },
    enable: {
      path: "enable",
      confirm: (email) => `确定重新启用 ${email} 吗？启用会占用 1 个试用席位，需有空余名额。`,
      success: (email) => `已启用 ${email}`,
    },
    revoke: {
      path: "revoke-sessions",
      confirm: (email) => `确定撤销 ${email} 的全部登录会话吗？该账号需要重新登录。`,
      success: (email) => `已撤销 ${email} 的登录会话`,
    },
  };

  async function accountAction(action, id) {
    const def = ACCOUNT_ACTIONS[action];
    if (!def) return;
    const acc = findAccount(id);
    if (!acc) {
      showError("未找到该账号，可能数据已变化，请点击「刷新数据」后重试。");
      return;
    }
    const email = acc.email || acc.username || String(acc.id);
    if (action === "disable" && acc.role === "admin") {
      showError("不能停用管理员账号。");
      return;
    }
    if (action === "enable" && acc.role === "admin") {
      showError("管理员账号默认启用，无需启用。");
      return;
    }
    await runAdminAction({
      url: `/api/admin/accounts/${encodeURIComponent(String(acc.id))}/${def.path}`,
      confirmText: def.confirm(email),
      successText: def.success(email),
    });
  }

  async function runNetworkProbe() {
    if (state.probing) return;
    state.probing = true;
    hideError();
    renderAdmin();
    try {
      const res = await apiFetch("/api/admin/network-probe", { method: "POST" });
      state.probeResults = Array.isArray(res.probes) ? res.probes : [];
      showFlash("测速完成，请查看各端点 TCP/TLS、上传速率与 TTFB。");
    } catch (err) {
      const denied = deniedForError(err);
      if (denied) {
        renderDenied(denied);
        return;
      }
      showError(`测速失败：${errMsg(err)}`);
    } finally {
      state.probing = false;
      renderAdmin();
    }
  }

  async function toggleAsrEngine(nextEngine) {
    const asr = (state.overview && state.overview.asr) || {};
    const target = nextEngine === "stepfun" ? "stepfun" : "omni";
    if (target === "stepfun" && !asr.stepfun_configured) {
      showError("未检测到 ASR_API_KEY，请先在服务端环境变量配置 StepFun API Key 并重新部署。");
      return;
    }
    const label = target === "stepfun" ? asr.stepfun_model || "stepaudio-2.5-asr" : asr.omni_model || "qwen3.8-omni-flash";
    await runAdminAction({
      url: "/api/admin/settings",
      body: { asr_engine: target },
      confirmText: `确认将 ASR 语音转写引擎切换为 ${label}？切换立即对新练习生效。`,
      successText: `已将 ASR 引擎切换为 ${label}`,
    });
  }

  async function toggleSignup() {
    const trial = (state.overview && state.overview.trial) || {};
    const next = !trial.signup_open;
    if (next && Number(trial.seats_remaining) <= 0) {
      showError("当前名额已满，释放席位后才能开放报名。");
      return;
    }
    await runAdminAction({
      url: "/api/admin/settings",
      body: { signup_open: next },
      confirmText: next
        ? "确定重新开放报名吗？"
        : "关闭报名后，新用户将无法提交试用申请（已登录用户不受影响）。确定关闭吗？",
      successText: (res) => {
        const effectiveOpen = !!(res && res.trial && res.trial.signup_open);
        if (next && !effectiveOpen) return "报名配置已更新，但当前名额已满，释放席位后才会开放报名。";
        return next ? "报名已开放。" : "报名已关闭。";
      },
    });
  }

  async function submitInviteForm() {
    if (state.busy) return;
    const input = document.getElementById("invite-days");
    const raw = input ? String(input.value || "").trim() : "";
    let days = null;
    if (raw !== "") {
      const n = Number(raw);
      if (!Number.isInteger(n) || n < 1 || n > 365) {
        showError("有效天数需为 1–365 的整数；留空表示永不过期。");
        if (input) {
          try {
            input.focus();
          } catch {}
        }
        return;
      }
      days = n;
    }
    await runAdminAction({
      url: "/api/admin/invite/rotate",
      body: { expires_in_days: days },
      confirmText: "轮换后旧邀请码立即失效，确定生成新邀请码吗？",
      onSuccess: (res) => {
        state.inviteReveal = {
          code: res && res.invite_code ? String(res.invite_code) : "",
          expiresAt: res ? res.expires_at ?? null : null,
        };
        state.scrollToInvite = true;
      },
      successText: "新邀请码已生成：明文只在本次显示，请立即复制发送给试用者。",
    });
  }

  async function copyInvite(trigger) {
    const reveal = state.inviteReveal;
    const code = reveal && reveal.code ? String(reveal.code) : "";
    if (!code) {
      showError("没有可复制的邀请码，请先生成新邀请码。");
      return;
    }
    const oldHtml = trigger ? trigger.innerHTML : "";
    const ok = await copyText(code);
    if (!ok) {
      showError("复制失败，请长按或手动选择邀请码文本进行复制。");
      return;
    }
    showFlash("邀请码已复制，请粘贴发送给试用者。");
    if (trigger && trigger.isConnected) {
      trigger.innerHTML = `${icon("check", 16)} 已复制`;
      trigger.disabled = true;
      setTimeout(() => {
        if (trigger.isConnected) {
          trigger.innerHTML = oldHtml;
          trigger.disabled = false;
        }
      }, 1600);
    }
  }

  async function logoutNonAdmin() {
    if (state.busy) return;
    let ok = false;
    try {
      ok = window.confirm("确定退出当前账号吗？");
    } catch {
      ok = false;
    }
    if (!ok) return;
    state.busy = true;
    hideError();
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
      window.location.href = "/";
    } catch (err) {
      if (err && err.status === 401) {
        window.location.href = "/";
        return;
      }
      state.busy = false;
      const denied = deniedForError(err);
      if (denied) renderDenied(denied);
      else showError(errMsg(err));
    }
  }

  /* ------------------------------------------------------------------------
     Delegated events & init
     ------------------------------------------------------------------------ */

  function bindEvents() {
    document.addEventListener("click", (e) => {
      const target = e.target;
      if (!target || !target.closest) return;
      const trigger = target.closest("[data-admin-action]");
      if (!trigger) return;
      const action = trigger.dataset.adminAction;
      if (action === "dismiss-error") {
        hideError();
        return;
      }
      if (action === "refresh") {
        refreshData();
        return;
      }
      if (action === "recheck") {
        initialLoad();
        return;
      }
      if (action === "logout-nonadmin") {
        logoutNonAdmin();
        return;
      }
      if (action === "toggle-signup") {
        toggleSignup();
        return;
      }
      if (action === "toggle-asr") {
        toggleAsrEngine(trigger.dataset.asrNext);
        return;
      }
      if (action === "network-probe") {
        runNetworkProbe();
        return;
      }
      if (action === "copy-invite") {
        copyInvite(trigger);
        return;
      }
      if (["approve", "reject", "disable", "enable", "revoke"].includes(action)) {
        accountAction(action, trigger.dataset.accountId);
      }
    });

    document.addEventListener("submit", (e) => {
      const form = e.target;
      if (form && form.id === "invite-form") {
        e.preventDefault();
        submitInviteForm();
      }
    });
  }

  function init() {
    els.app = document.getElementById("admin-app");
    els.flash = document.getElementById("admin-flash");
    els.error = document.getElementById("admin-error");
    els.account = document.getElementById("admin-account");
    if (!els.app) return;
    bindEvents();
    initialLoad();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
