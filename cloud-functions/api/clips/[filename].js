/**
 * Authenticated audio clip delivery directly from EdgeOne Pages Blob.
 *
 * Overrides the Python catch-all for GET /api/clips/:filename so audio
 * streams directly from Blob with zero Python hop, while enforcing the exact
 * same session + ownership rules as FastAPI.
 */
import crypto from "node:crypto";
import { createClient } from "@edgeone/makers-pg";
import { getStore } from "@edgeone/pages-blob";

const STORE_NAME = "italk-clips";
const SESSION_COOKIE = "italk_session";
const FILENAME_RE = /^[a-zA-Z0-9._-]{1,120}\.(wav|mp3)$/;

function getEnv(context, name) {
  if (context && context.env && context.env[name] !== undefined) {
    return String(context.env[name]);
  }
  return process.env[name] || "";
}

function normalizePgUrl(rawUrl) {
  const cleaned = String(rawUrl || "").trim().replace(/\/+$/, "");
  if (!cleaned) return "";
  return cleaned.endsWith("/rest/v1") ? cleaned.slice(0, -8) : cleaned;
}

function parseCookie(cookieHeader, name) {
  if (!cookieHeader) return "";
  const parts = cookieHeader.split(";");
  for (const part of parts) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const k = part.slice(0, idx).trim();
    if (k === name) {
      return decodeURIComponent(part.slice(idx + 1).trim());
    }
  }
  return "";
}

function sha256Hex(value) {
  return crypto.createHash("sha256").update(value, "utf8").digest("hex");
}

function nowUtcNaiveIso() {
  return new Date().toISOString().slice(0, 19);
}

function jsonError(detail, code, status) {
  const body = code ? { detail, code } : { detail };
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "same-origin",
      "X-Frame-Options": "DENY",
    },
  });
}

export async function onRequestGet(context) {
  const { request, params } = context;
  const filename = String((params && params.filename) || "").trim();
  if (!FILENAME_RE.test(filename)) {
    return jsonError("未找到音频切片。", null, 404);
  }

  const token = parseCookie(request.headers.get("cookie") || "", SESSION_COOKIE);
  if (!token) {
    return jsonError("请先登录。", "AUTH_REQUIRED", 401);
  }

  const pgUrl = normalizePgUrl(
    getEnv(context, "ITALK_PG_URL") || getEnv(context, "MY_PG_URL")
  );
  const pgSecret = (
    getEnv(context, "ITALK_PG_SECRET_KEY") || getEnv(context, "MY_PG_SECRET_KEY")
  ).trim();
  if (!pgUrl || !pgSecret) {
    return jsonError("数据库服务未配置。", "DB_UNAVAILABLE", 500);
  }

  const db = createClient(pgUrl, pgSecret);
  const tokenHash = sha256Hex(token);
  const nowIso = nowUtcNaiveIso();

  const { data: sessionRow, error: sessErr } = await db
    .from("auth_sessions")
    .select("account_id")
    .eq("token_hash", tokenHash)
    .is("revoked_at", null)
    .gt("expires_at", nowIso)
    .limit(1)
    .maybeSingle();

  if (sessErr || !sessionRow || !sessionRow.account_id) {
    return jsonError("请先登录。", "AUTH_REQUIRED", 401);
  }

  const userId = String(sessionRow.account_id);
  const { data: accountRow, error: acctErr } = await db
    .from("accounts")
    .select("id,status")
    .eq("id", userId)
    .limit(1)
    .maybeSingle();

  if (acctErr || !accountRow || accountRow.status === "disabled") {
    return jsonError("请先登录。", "AUTH_REQUIRED", 401);
  }
  if (accountRow.status === "pending_review") {
    return jsonError("试用名额审核中，请等待管理员确认。", "PENDING_REVIEW", 403);
  }

  const u1 = `/api/clips/${filename}`;
  const u2 = `/clips/${filename}`;
  const { data: ownedRow, error: ownErr } = await db
    .from("practice_sessions")
    .select("id")
    .eq("user_id", userId)
    .or(
      `highlight_clip_url.eq.${u1},highlight_clip_url.eq.${u2},improve_clip_url.eq.${u1},improve_clip_url.eq.${u2}`
    )
    .limit(1)
    .maybeSingle();

  if (ownErr || !ownedRow) {
    return jsonError("未找到音频切片。", null, 404);
  }

  const store = getStore(STORE_NAME);
  const audioData = await store.get(filename, { type: "arrayBuffer" });
  if (!audioData) {
    return jsonError("未找到音频切片。", null, 404);
  }

  const contentType = filename.toLowerCase().endsWith(".mp3") ? "audio/mpeg" : "audio/wav";
  return new Response(audioData, {
    status: 200,
    headers: {
      "Content-Type": contentType,
      "Cache-Control": "private, no-store",
      "Accept-Ranges": "bytes",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "same-origin",
      "X-Frame-Options": "DENY",
    },
  });
}
