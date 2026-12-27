/**
 * Authenticated audio clip delivery directly from EdgeOne Pages Blob.
 *
 * Overrides the Python catch-all for GET /api/clips/:filename so audio
 * streams directly from Blob with zero Python hop, while enforcing the exact
 * same session + ownership rules as FastAPI.
 *
 * Notes:
 * - @edgeone/makers-pg implements a PostgREST subset only (eq/neq/gt/gte/lt/
 *   lte/like/ilike/is/in/order/limit/range/single/maybeSingle). It has no
 *   `.or()` query builder, so ownership is checked with two supported `.in()`
 *   queries instead of a single `.or()` filter.
 * - Audio elements (especially iOS Safari/WebKit) request `Range: bytes=...`
 *   and expect `206 Partial Content`; a bare 200 can leave the player stuck at
 *   0:00 / 0:00. We therefore honour single byte ranges (416 when unsatisfiable).
 * - Blob reads use `consistency: "strong"` to bypass the CDN read cache so a
 *   freshly sliced clip is immediately playable (reads default to "eventual").
 */
import crypto from "node:crypto";
import { createClient } from "@edgeone/makers-pg";
import { getStore } from "@edgeone/pages-blob";

const STORE_NAME = "italk-clips";
const SESSION_COOKIE = "italk_session";
const FILENAME_RE = /^[a-zA-Z0-9._-]{1,120}\.(wav|mp3)$/;
const CLIP_RESPONSE_HEADERS = {
  "Cache-Control": "private, no-store",
  "Accept-Ranges": "bytes",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "same-origin",
  "X-Frame-Options": "DENY",
};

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

function parseByteRange(rangeHeader, totalBytes) {
  if (!rangeHeader || totalBytes <= 0) return { kind: "none" };
  const match = /^bytes=(\d*)-(\d*)$/.exec(String(rangeHeader).trim());
  if (!match || (match[1] === "" && match[2] === "")) {
    // Malformed or multi-range request: RFC 9110 allows ignoring Range and
    // replying with the full representation.
    return { kind: "ignore" };
  }
  if (match[1] === "") {
    const suffixLength = Number(match[2]);
    if (!Number.isFinite(suffixLength) || suffixLength <= 0) {
      return { kind: "unsatisfiable" };
    }
    return { kind: "partial", start: Math.max(0, totalBytes - suffixLength), end: totalBytes - 1 };
  }
  const start = Number(match[1]);
  if (!Number.isFinite(start) || start < 0) return { kind: "ignore" };
  if (start >= totalBytes) return { kind: "unsatisfiable" };
  let end = match[2] === "" ? totalBytes - 1 : Number(match[2]);
  if (!Number.isFinite(end) || end < start) return { kind: "ignore" };
  end = Math.min(end, totalBytes - 1);
  return { kind: "partial", start, end };
}

function audioResponse(audioData, contentType, rangeHeader) {
  const bytes =
    audioData instanceof ArrayBuffer
      ? new Uint8Array(audioData)
      : new Uint8Array(audioData.buffer, audioData.byteOffset, audioData.byteLength);
  const totalBytes = bytes.byteLength;
  const parsed = parseByteRange(rangeHeader, totalBytes);

  if (parsed.kind === "unsatisfiable") {
    return new Response(null, {
      status: 416,
      headers: { ...CLIP_RESPONSE_HEADERS, "Content-Range": `bytes */${totalBytes}` },
    });
  }
  if (parsed.kind === "partial") {
    const chunk = bytes.slice(parsed.start, parsed.end + 1);
    return new Response(chunk, {
      status: 206,
      headers: {
        ...CLIP_RESPONSE_HEADERS,
        "Content-Type": contentType,
        "Content-Range": `bytes ${parsed.start}-${parsed.end}/${totalBytes}`,
        "Content-Length": String(chunk.byteLength),
      },
    });
  }
  return new Response(bytes, {
    status: 200,
    headers: {
      ...CLIP_RESPONSE_HEADERS,
      "Content-Type": contentType,
      "Content-Length": String(totalBytes),
    },
  });
}

async function clipIsOwnedBy(db, userId, filename) {
  const urls = [`/api/clips/${filename}`, `/clips/${filename}`];
  const queryFor = (column) =>
    db
      .from("practice_sessions")
      .select("id")
      .eq("user_id", userId)
      .in(column, urls)
      .limit(1)
      .maybeSingle();
  const [highlight, improve] = await Promise.all([
    queryFor("highlight_clip_url"),
    queryFor("improve_clip_url"),
  ]);
  return {
    owned: Boolean(highlight.data || improve.data),
    error: highlight.error || improve.error || null,
  };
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

  let owned = false;
  let ownErr = null;
  try {
    ({ owned, error: ownErr } = await clipIsOwnedBy(db, userId, filename));
  } catch (err) {
    ownErr = { code: "CLIP_LOOKUP_FAILED", message: err && err.message ? err.message : String(err) };
  }
  if (ownErr) {
    console.error(
      "[clips] ownership lookup failed:",
      ownErr.code || ownErr.message || "unknown error"
    );
    return jsonError("切片鉴权服务暂不可用，请稍后重试。", "CLIP_LOOKUP_FAILED", 503);
  }
  if (!owned) {
    return jsonError("未找到音频切片。", null, 404);
  }

  let audioData = null;
  try {
    const store = getStore(STORE_NAME);
    audioData = await store.get(filename, { type: "arrayBuffer", consistency: "strong" });
  } catch (err) {
    console.error("[clips] blob read failed:", err && err.message ? err.message : String(err));
    return jsonError("音频切片存储暂不可用，请稍后重试。", "CLIP_STORAGE_UNAVAILABLE", 503);
  }
  if (!audioData) {
    return jsonError("未找到音频切片。", null, 404);
  }

  const contentType = filename.toLowerCase().endsWith(".mp3") ? "audio/mpeg" : "audio/wav";
  return audioResponse(audioData, contentType, request.headers.get("range"));
}

export async function onRequestHead(context) {
  // Some media stacks probe clip metadata with HEAD before issuing Range GETs.
  const response = await onRequestGet(context);
  return new Response(null, { status: response.status, headers: response.headers });
}
