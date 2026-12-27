/**
 * Internal Blob storage bridge for Python Cloud Functions.
 *
 * EdgeOne Pages Blob (@edgeone/pages-blob) only ships a Node.js SDK, so the
 * Python backend delegates clip PUT/GET/DELETE here over HTTPS using the
 * shared secret header `X-Internal-Blob-Secret`.
 */
import crypto from "node:crypto";
import { getStore } from "@edgeone/pages-blob";

const STORE_NAME = "italk-clips";
const KEY_RE = /^[a-zA-Z0-9._-]{1,120}$/;

function secretsMatch(expected, actual) {
  if (!expected || !actual) return false;
  const a = Buffer.from(String(expected), "utf8");
  const b = Buffer.from(String(actual), "utf8");
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function getEnv(context, name) {
  if (context && context.env && context.env[name] !== undefined) {
    return String(context.env[name]);
  }
  return process.env[name] || "";
}

function jsonResponse(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

export async function onRequest(context) {
  const { request } = context;
  const expected = getEnv(context, "ITALK_BLOB_BRIDGE_SECRET").trim();
  const supplied = (request.headers.get("x-internal-blob-secret") || "").trim();
  if (!secretsMatch(expected, supplied)) {
    return new Response("Not Found", { status: 404 });
  }

  const url = new URL(request.url);
  const key = (url.searchParams.get("key") || "").trim();
  if (!KEY_RE.test(key)) {
    return jsonResponse({ detail: "Invalid key" }, 400);
  }

  const store = getStore(STORE_NAME);
  const method = (request.method || "GET").toUpperCase();

  if (method === "PUT") {
    const buf = await request.arrayBuffer();
    if (buf.byteLength === 0 || buf.byteLength > 10 * 1024 * 1024) {
      return jsonResponse({ detail: "Invalid payload size" }, 400);
    }
    await store.set(key, buf);
    return jsonResponse({ ok: true, key, bytes: buf.byteLength });
  }

  if (method === "GET") {
    // Clips are written immediately before they are read back; bypass the CDN
    // read cache (default "eventual") so the new object is visible at once.
    const data = await store.get(key, { type: "arrayBuffer", consistency: "strong" });
    if (!data) {
      return new Response("Not Found", { status: 404 });
    }
    const contentType = key.toLowerCase().endsWith(".mp3") ? "audio/mpeg" : "audio/wav";
    return new Response(data, {
      status: 200,
      headers: {
        "Content-Type": contentType,
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
      },
    });
  }

  if (method === "DELETE") {
    await store.delete(key);
    return jsonResponse({ ok: true, key });
  }

  return jsonResponse({ detail: "Method Not Allowed" }, 405);
}
