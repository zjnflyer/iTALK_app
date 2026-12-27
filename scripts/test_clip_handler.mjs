#!/usr/bin/env node
/**
 * Zero-dependency regression harness for the EdgeOne clip handler:
 *   cloud-functions/api/clips/[filename].js
 *
 * It copies the real handler into an isolated temp directory next to strict
 * stub packages for the two bare imports it uses:
 *
 *   @edgeone/makers-pg@0.0.2  - Query surface identical to the published
 *                               0.0.2 package: eq/neq/gt/gte/lt/lte/like/ilike/
 *                               is/in/order/limit/range/single/maybeSingle/
 *                               select/insert/update/delete/upsert. There is
 *                               intentionally NO .or() (calling it throws
 *                               TypeError, exactly like production).
 *   @edgeone/pages-blob       - records get(key, options) calls and returns
 *                               preset ArrayBuffers (or null for missing keys).
 *
 * `globalThis.fetch` is replaced with a tiny PostgREST-style emulator. It
 * evaluates the query string the real SDK builds (column filters including
 * `in.(...)`, `is.null`, `gt`, `eq`, `limit`, `offset`, `select`, `order`) and
 * only returns rows that genuinely match. Ownership is therefore verified by
 * the query the handler actually sends, not by a blanket success response.
 *
 * Usage:
 *   node scripts/test_clip_handler.mjs
 *
 * Optional (for checking a snapshot / reconstructed baseline):
 *   CLIP_HANDLER_PATH=/path/to/[filename].js node scripts/test_clip_handler.mjs
 *
 * Exit code is 0 only if every case passes. No npm dependencies, no network,
 * no real database or blob store, and no real secrets are read.
 */
import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const DEFAULT_HANDLER = path.join(REPO_ROOT, "cloud-functions", "api", "clips", "[filename].js");
const HANDLER_SRC = process.env.CLIP_HANDLER_PATH
  ? path.resolve(process.env.CLIP_HANDLER_PATH)
  : DEFAULT_HANDLER;

const STORE_NAME = "italk-clips";
const PG_URL = "https://database.clip-harness.test/rest/v1";
const PG_SECRET = "clip-harness-stub-secret";
const TOKEN = "clip-harness-valid-session-token";
const USER1 = "acct-u1";
const USER2 = "acct-u2";

// ---------------------------------------------------------------------------
// Embedded stub packages (written into the temp dir; no npm install needed)
// ---------------------------------------------------------------------------

const MAKERS_PG_STUB = String.raw`
// Strict API-surface stub of @edgeone/makers-pg@0.0.2.
// The supported Query methods are exactly the real 0.0.2 set. There is
// deliberately no .or(), .not(), .match(), .filter(), .csv() or .count():
// calling a missing method throws TypeError just like the published package.
function makeError(message, code) {
  return { message: String(message), code: code || undefined };
}

function failedQuery(client, error) {
  const q = new Query(client, "");
  q._failed = error;
  return q;
}

function normalizeBaseUrl(value) {
  let out = String(value).trim().replace(/\/+$/, "");
  out = out.replace(/\/rest\/v1$/i, "").replace(/\/+$/, "");
  return out;
}

function encodeFilterValue(value) {
  if (value === null) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function escapeLikePattern(value) {
  return String(value).replace(/%/g, "*");
}

class Query {
  constructor(client, table) {
    this._client = client;
    this._table = table;
    this._method = "GET";
    this._body = undefined;
    this._filters = [];
    this._orders = [];
    this._columns = "*";
    this._limit = undefined;
    this._range = undefined;
    this._want = "many";
    this._prefer = [];
    this._onConflict = undefined;
    this._selectCalled = false;
    this._failed = null;
    this._promise = null;
  }
  select(columns) {
    this._selectCalled = true;
    if (columns != null && String(columns).trim()) this._columns = String(columns);
    if (this._method !== "GET") this._prefer.push("return=representation");
    return this;
  }
  insert(values) {
    this._method = "POST";
    this._body = values;
    return this;
  }
  upsert(values) {
    this._method = "POST";
    this._body = values;
    this._prefer.push("resolution=merge-duplicates", "return=representation");
    this._selectCalled = true;
    return this;
  }
  update(values) {
    this._method = "PATCH";
    this._body = values;
    return this;
  }
  delete() {
    this._method = "DELETE";
    return this;
  }
  eq(column, value) { this._filters.push([column, "eq", value]); return this; }
  neq(column, value) { this._filters.push([column, "neq", value]); return this; }
  gt(column, value) { this._filters.push([column, "gt", value]); return this; }
  gte(column, value) { this._filters.push([column, "gte", value]); return this; }
  lt(column, value) { this._filters.push([column, "lt", value]); return this; }
  lte(column, value) { this._filters.push([column, "lte", value]); return this; }
  like(column, pattern) { this._filters.push([column, "like", escapeLikePattern(pattern)]); return this; }
  ilike(column, pattern) { this._filters.push([column, "ilike", escapeLikePattern(pattern)]); return this; }
  is(column, value) { this._filters.push([column, "is", value]); return this; }
  in(column, values) { this._filters.push([column, "in", values]); return this; }
  order(column, options) {
    const ascending = !options || options.ascending !== false;
    this._orders.push(column + "." + (ascending ? "asc" : "desc"));
    return this;
  }
  limit(count) {
    this._limit = count;
    return this;
  }
  range(from, to) {
    this._range = [from, to];
    return this;
  }
  single() {
    this._want = "single";
    return this;
  }
  maybeSingle() {
    this._want = "maybeSingle";
    return this;
  }
  then(onFulfilled, onRejected) {
    return this._run().then(onFulfilled, onRejected);
  }
  _run() {
    if (!this._promise) this._promise = this._execute();
    return this._promise;
  }
  async _execute() {
    if (this._failed) return { data: null, error: this._failed };
    if ((this._method === "PATCH" || this._method === "DELETE") && this._filters.length === 0) {
      return {
        data: null,
        error: makeError(
          this._method === "PATCH" ? "update() requires a filter" : "delete() requires a filter",
          "FILTER_REQUIRED"
        ),
      };
    }
    const params = new URLSearchParams();
    if (this._method === "GET" || this._selectCalled) params.set("select", this._columns);
    for (const [column, op, value] of this._filters) {
      if (op === "in") {
        const joined = (Array.isArray(value) ? value : []).map(encodeFilterValue).join(",");
        params.append(column, "in.(" + joined + ")");
      } else if (op === "is") {
        params.append(column, "is." + encodeFilterValue(value));
      } else {
        params.append(column, op + "." + encodeFilterValue(value));
      }
    }
    if (this._orders.length) params.set("order", this._orders.join(","));
    if (this._limit != null) params.set("limit", String(this._limit));
    if (this._range) {
      params.set("offset", String(this._range[0]));
      params.set("limit", String(this._range[1] - this._range[0] + 1));
    }
    if (this._onConflict) params.set("on_conflict", this._onConflict);
    const extraHeaders = {};
    if (this._prefer.length) extraHeaders.Prefer = [...new Set(this._prefer)].join(",");
    return this._client.request(this._method, "/rest/v1/" + this._table, {
      query: params,
      body: this._body,
      extraHeaders: extraHeaders,
      want: this._want,
    });
  }
}

class Client {
  constructor(url, key, options) {
    this.url = url;
    this.key = key;
    this.headers = Object.assign({}, (options && options.headers) || {});
  }
  from(table) {
    const name = String(table || "");
    if (!name || name.includes(".") || name === "private" || name === "auth") {
      return failedQuery(this, makeError("from() only queries public", "RESOURCE_NOT_EXPOSED"));
    }
    return new Query(this, name);
  }
  async request(method, path, options) {
    const opts = options || {};
    const qs = opts.query && Array.from(opts.query.entries()).length ? "?" + opts.query.toString() : "";
    const url = this.url + path + qs;
    const headers = Object.assign(
      {
        apikey: this.key,
        Authorization: this.headers.Authorization || "Bearer " + this.key,
        Accept: "application/json",
      },
      this.headers,
      opts.extraHeaders || {}
    );
    const init = { method: method, headers: headers };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    let response;
    try {
      response = await fetch(url, init);
    } catch (err) {
      return {
        data: null,
        error: makeError(err instanceof Error ? err.message : String(err), "DATABASE_UNAVAILABLE"),
      };
    }
    const text = await response.text();
    let payload = null;
    if (text) {
      try { payload = JSON.parse(text); } catch { payload = { message: text }; }
    }
    if (!response.ok) {
      const message = payload && typeof payload === "object"
        ? (payload.message || payload.error || response.statusText)
        : response.statusText;
      const error = makeError(message, payload && typeof payload === "object" ? payload.code : undefined);
      if (!error.code) {
        if (response.status === 401) error.code = "API_KEY_INVALID";
        else if (response.status === 403) error.code = "DATABASE_PERMISSION_DENIED";
        else if (response.status === 404) error.code = "RESOURCE_NOT_EXPOSED";
        else if (response.status === 429) error.code = "RATE_LIMIT_EXCEEDED";
        else if (response.status === 503) error.code = "DATABASE_UNAVAILABLE";
      }
      return { data: null, error: error };
    }
    const rows = payload == null ? [] : Array.isArray(payload) ? payload : [payload];
    if (opts.want === "single") {
      if (rows.length === 0 || rows.length > 1) {
        return {
          data: null,
          error: makeError("JSON object requested, multiple (or no) rows returned", "PGRST116"),
        };
      }
      return { data: rows[0], error: null };
    }
    if (opts.want === "maybeSingle") {
      if (rows.length === 0) return { data: null, error: null };
      if (rows.length > 1) {
        return {
          data: null,
          error: makeError("JSON object requested, multiple (or no) rows returned", "PGRST116"),
        };
      }
      return { data: rows[0], error: null };
    }
    return { data: rows, error: null };
  }
}

export function createClient(url, key, options) {
  if (!url) throw new Error("createClient(url, key) requires a Database URL");
  if (!key) throw new Error("createClient(url, key) requires a Publishable Key or Secret");
  return new Client(normalizeBaseUrl(url), String(key), options || {});
}
`;

const PAGES_BLOB_STUB = String.raw`
// Recording stub of @edgeone/pages-blob. The harness installs its state on
// globalThis before importing the handler. Blobs are keyed by (store, key), so
// a wrong store name behaves like a missing blob instead of silently passing.
function harnessState() {
  const s = globalThis.__ITALK_CLIP_TEST_STATE__;
  if (!s) throw new Error("clip harness state is not installed");
  return s;
}

export function getStore(name) {
  const storeName = String(name);
  return {
    async get(key, options) {
      const s = harnessState();
      const recorded = {
        store: storeName,
        key: String(key),
        options: options === undefined ? undefined : Object.assign({}, options),
      };
      s.blobCalls.push(recorded);
      const blobs = s.stores.get(storeName);
      if (!blobs) return null;
      const value = blobs.get(String(key));
      if (value === undefined) return null;
      return value.slice(0);
    },
    async set(key, value) {
      harnessState().blobWrites.push({ store: storeName, key: String(key), bytes: value && value.byteLength });
      throw new Error("pages-blob stub: writes are not expected in a clip GET handler test");
    },
    async delete(key) {
      harnessState().blobWrites.push({ store: storeName, key: String(key) });
      throw new Error("pages-blob stub: deletes are not expected in a clip GET handler test");
    },
  };
}
`;

const REQUIRED_QUERY_METHODS = [
  "eq",
  "neq",
  "gt",
  "gte",
  "lt",
  "lte",
  "like",
  "ilike",
  "is",
  "in",
  "order",
  "limit",
  "range",
  "single",
  "maybeSingle",
  "select",
  "insert",
  "update",
  "delete",
  "upsert",
];

// ---------------------------------------------------------------------------
// PostgREST-style fetch emulator
// ---------------------------------------------------------------------------

function sha256Hex(value) {
  return crypto.createHash("sha256").update(value, "utf8").digest("hex");
}

function deterministicBytes(length, seed) {
  const buf = Buffer.alloc(length);
  let state = (Math.imul(seed >>> 0, 2654435761) + 0x9e3779b9) >>> 0;
  for (let i = 0; i < length; i++) {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    buf[i] = (state >>> 24) & 0xff;
  }
  return buf;
}

function compareValues(a, b) {
  const aString = String(a);
  const bString = String(b);
  const bothNumeric = /^-?\d+(?:\.\d+)?$/.test(aString) && /^-?\d+(?:\.\d+)?$/.test(bString);
  if (bothNumeric) {
    const an = Number(aString);
    const bn = Number(bString);
    return an < bn ? -1 : an > bn ? 1 : 0;
  }
  return aString < bString ? -1 : aString > bString ? 1 : 0;
}

function splitInItems(inner) {
  if (inner === "") return [];
  const items = [];
  let current = "";
  let quote = null;
  for (let i = 0; i < inner.length; i++) {
    const ch = inner[i];
    if (quote) {
      if (ch === "\\" && i + 1 < inner.length) {
        current += inner[++i];
      } else if (ch === quote) {
        quote = null;
      } else {
        current += ch;
      }
    } else if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === ",") {
      items.push(current);
      current = "";
    } else {
      current += ch;
    }
  }
  items.push(current);
  return items;
}

function likePatternToRegExp(pattern, flags) {
  let source = "";
  for (const ch of String(pattern)) {
    if (ch === "*" || ch === "%") source += ".*";
    else if (ch === "_") source += ".";
    else source += ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }
  return new RegExp("^" + source + "$", flags);
}

/** Turn a PostgREST filter value such as "eq.x", "is.null" or "in.(a,b)" into a predicate. */
function parseFilter(raw) {
  const dot = raw.indexOf(".");
  if (dot <= 0) throw new Error("malformed filter expression: " + raw);
  const op = raw.slice(0, dot);
  const value = raw.slice(dot + 1);
  switch (op) {
    case "eq":
      return (cell) => cell !== null && cell !== undefined && String(cell) === value;
    case "neq":
      return (cell) => cell === null || cell === undefined || String(cell) !== value;
    case "gt":
      return (cell) => cell !== null && cell !== undefined && compareValues(cell, value) > 0;
    case "gte":
      return (cell) => cell !== null && cell !== undefined && compareValues(cell, value) >= 0;
    case "lt":
      return (cell) => cell !== null && cell !== undefined && compareValues(cell, value) < 0;
    case "lte":
      return (cell) => cell !== null && cell !== undefined && compareValues(cell, value) <= 0;
    case "is": {
      if (value === "null") return (cell) => cell === null || cell === undefined;
      if (value === "true") return (cell) => cell === true;
      if (value === "false") return (cell) => cell === false;
      throw new Error("unsupported is." + value + " filter in clip harness stub");
    }
    case "in": {
      if (!value.startsWith("(") || !value.endsWith(")")) {
        throw new Error("malformed in filter: " + raw);
      }
      const items = splitInItems(value.slice(1, -1));
      return (cell) => cell !== null && cell !== undefined && items.includes(String(cell));
    }
    case "like": {
      const re = likePatternToRegExp(value, "");
      return (cell) => cell !== null && cell !== undefined && re.test(String(cell));
    }
    case "ilike": {
      const re = likePatternToRegExp(value, "i");
      return (cell) => cell !== null && cell !== undefined && re.test(String(cell));
    }
    default:
      throw new Error(
        'unsupported filter operator "' + op + '" (the @edgeone/makers-pg 0.0.2 query builder has no such filter)'
      );
  }
}

/**
 * Build the mock fetch used by the makers-pg stub.
 * Only rows matching every query-string filter are returned; unknown tables,
 * columns, operators or logical filters produce a PostgREST-like 4xx instead
 * of silently succeeding.
 */
function createFetchMock(state, db) {
  const { tables, schema, secret } = db;
  return async function fetchMock(input, init) {
    const initObj = init || {};
    const rawUrl =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.href
          : String(input && input.url ? input.url : input);
    const url = new URL(rawUrl);
    const method = String(initObj.method || "GET").toUpperCase();
    const record = {
      method,
      url: rawUrl,
      pathname: url.pathname,
      params: Array.from(url.searchParams.entries()),
      headers: initObj.headers ? Object.assign({}, initObj.headers) : {},
      status: 0,
      body: null,
    };
    state.dbCalls.push(record);

    const respond = (body, status) => {
      record.status = status;
      record.body = body;
      if (status >= 400) {
        state.dbErrors.push({
          status,
          method,
          path: url.pathname + url.search,
          body,
        });
      }
      return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      });
    };

    try {
      if (method !== "GET") {
        return respond(
          { message: "clip harness stub database is read-only (received " + method + ")" },
          405
        );
      }
      const prefix = "/rest/v1/";
      if (!url.pathname.startsWith(prefix)) {
        return respond({ message: "unexpected database path: " + url.pathname }, 404);
      }
      const table = decodeURIComponent(url.pathname.slice(prefix.length));
      if (!Object.prototype.hasOwnProperty.call(schema, table)) {
        return respond({ message: 'relation "public.' + table + '" does not exist', code: "42P01" }, 404);
      }
      const headers = initObj.headers || {};
      if (headers.apikey !== secret || headers.Authorization !== "Bearer " + secret) {
        return respond({ message: "invalid apikey / Authorization header", code: "API_KEY_INVALID" }, 401);
      }

      // --- select projection ---
      const selectRaw = url.searchParams.get("select") || "*";
      let columns = null;
      if (selectRaw.trim() !== "*") {
        columns = selectRaw
          .split(",")
          .map((part) => part.trim())
          .filter(Boolean);
        for (const column of columns) {
          if (!schema[table].includes(column)) {
            return respond({ message: "column " + table + "." + column + " does not exist" }, 400);
          }
        }
      }

      // --- filters ---
      const control = new Set(["select", "order", "limit", "offset", "on_conflict"]);
      const predicates = [];
      for (const [key, raw] of url.searchParams) {
        if (control.has(key)) continue;
        if (key === "or" || key === "and") {
          return respond(
            {
              message:
                'logical filter "' +
                key +
                '" is not available through the @edgeone/makers-pg 0.0.2 query builder surface',
            },
            400
          );
        }
        if (!schema[table].includes(key)) {
          return respond({ message: "column " + table + "." + key + " does not exist" }, 400);
        }
        try {
          predicates.push([key, parseFilter(raw)]);
        } catch (err) {
          return respond({ message: err instanceof Error ? err.message : String(err) }, 400);
        }
      }

      let rows = tables[table].filter((row) => predicates.every(([column, predicate]) => predicate(row[column])));

      // --- order (PostgREST syntax: col.asc,col.desc) ---
      const orderRaw = url.searchParams.get("order");
      if (orderRaw) {
        const specs = orderRaw
          .split(",")
          .map((part) => part.trim())
          .filter(Boolean)
          .map((part) => {
            const pieces = part.split(".");
            return { column: pieces[0], desc: (pieces[1] || "asc").toLowerCase() === "desc" };
          });
        for (const spec of specs) {
          if (!schema[table].includes(spec.column)) {
            return respond({ message: "column " + table + "." + spec.column + " does not exist" }, 400);
          }
        }
        rows = rows.slice().sort((a, b) => {
          for (const spec of specs) {
            const av = a[spec.column];
            const bv = b[spec.column];
            if (av === bv) continue;
            if (av === null || av === undefined) return spec.desc ? 1 : -1;
            if (bv === null || bv === undefined) return spec.desc ? -1 : 1;
            const order = compareValues(av, bv);
            if (order !== 0) return spec.desc ? -order : order;
          }
          return 0;
        });
      }

      // --- offset / limit ---
      const offsetRaw = url.searchParams.get("offset");
      const limitRaw = url.searchParams.get("limit");
      let offset = 0;
      let limit = Infinity;
      if (offsetRaw !== null) {
        if (!/^\d+$/.test(offsetRaw)) return respond({ message: "invalid offset: " + offsetRaw }, 400);
        offset = Number(offsetRaw);
      }
      if (limitRaw !== null) {
        if (!/^\d+$/.test(limitRaw)) return respond({ message: "invalid limit: " + limitRaw }, 400);
        limit = Number(limitRaw);
      }
      rows = rows.slice(offset, offset + limit);

      // --- projection ---
      const projected = columns
        ? rows.map((row) => {
            const out = {};
            for (const column of columns) out[column] = row[column] === undefined ? null : row[column];
            return out;
          })
        : rows.map((row) => Object.assign({}, row));

      return respond(projected, 200);
    } catch (err) {
      return respond(
        { message: "clip harness stub database crashed: " + (err instanceof Error ? err.message : String(err)) },
        500
      );
    }
  };
}

// ---------------------------------------------------------------------------
// Harness
// ---------------------------------------------------------------------------

async function main() {
  if (typeof fetch !== "function" || typeof Response !== "function" || typeof Request !== "function") {
    console.error("This harness requires Node.js >= 18 (global fetch/Request/Response).");
    process.exitCode = 1;
    return;
  }
  if (!fs.existsSync(HANDLER_SRC)) {
    console.error("Handler not found: " + HANDLER_SRC);
    process.exitCode = 2;
    return;
  }

  const handlerSource = fs.readFileSync(HANDLER_SRC);
  const handlerHash = crypto.createHash("sha256").update(handlerSource).digest("hex");
  const handlerStat = fs.statSync(HANDLER_SRC);

  console.log("iTALK /api/clips handler regression harness (zero npm deps)");
  console.log("handler: " + HANDLER_SRC + (process.env.CLIP_HANDLER_PATH ? "  [CLIP_HANDLER_PATH override]" : ""));
  console.log("handler sha256: " + handlerHash);
  console.log("handler mtime: " + handlerStat.mtime.toISOString());
  console.log("stub: @edgeone/makers-pg@0.0.2 strict Query surface (no .or())");
  console.log("stub: @edgeone/pages-blob records get(key, options), returns preset ArrayBuffer");
  console.log("");

  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "italk-clip-handler-test-"));
  const originalFetch = globalThis.fetch;

  try {
    // --- 1. Build isolated package tree + copy the real handler ---
    const makersDir = path.join(tempRoot, "node_modules", "@edgeone", "makers-pg");
    const blobDir = path.join(tempRoot, "node_modules", "@edgeone", "pages-blob");
    const copiedHandler = path.join(tempRoot, "api", "clips", "[filename].js");
    fs.mkdirSync(makersDir, { recursive: true });
    fs.mkdirSync(blobDir, { recursive: true });
    fs.mkdirSync(path.dirname(copiedHandler), { recursive: true });
    fs.writeFileSync(
      path.join(tempRoot, "package.json"),
      JSON.stringify({ name: "italk-clip-handler-test", private: true, type: "module" }, null, 2),
      "utf8"
    );
    fs.writeFileSync(
      path.join(makersDir, "package.json"),
      JSON.stringify(
        {
          name: "@edgeone/makers-pg",
          version: "0.0.2",
          type: "module",
          main: "./index.js",
          exports: { ".": "./index.js" },
        },
        null,
        2
      ),
      "utf8"
    );
    fs.writeFileSync(path.join(makersDir, "index.js"), MAKERS_PG_STUB, "utf8");
    fs.writeFileSync(
      path.join(blobDir, "package.json"),
      JSON.stringify(
        {
          name: "@edgeone/pages-blob",
          version: "0.0.0-clip-harness-stub",
          type: "module",
          main: "./index.js",
          exports: { ".": "./index.js" },
        },
        null,
        2
      ),
      "utf8"
    );
    fs.writeFileSync(path.join(blobDir, "index.js"), PAGES_BLOB_STUB, "utf8");
    fs.writeFileSync(copiedHandler, handlerSource);

    // --- 2. Fixtures: blobs, sessions, accounts, practice_sessions ---
    // Each practice_sessions row points at a clip URL in either URL form the
    // handler accepts (/api/clips/<name> or /clips/<name>) and in either the
    // highlight or improve column. Cases 08/16 deliberately put other blobs in
    // the store that this account does not own.
    const blobs = new Map();
    const storeBlobs = new Map();
    for (const [name, length, seed] of [
      ["hi_u1.mp3", 2048, 11], // owned via highlight_clip_url=/api/clips/...
      ["imp_u1.mp3", 1024, 12], // owned via improve_clip_url=/clips/...
      ["hi_u1.wav", 1500, 13], // owned wav
      ["hi_legacy.wav", 640, 14], // owned via highlight_clip_url=/clips/...
      ["imp_api.mp3", 512, 15], // owned via improve_clip_url=/api/clips/...
      ["other_u2.mp3", 2048, 16], // owned by another account only
      ["orphan.mp3", 1024, 17], // exists in blob store, no DB row
    ]) {
      const bytes = deterministicBytes(length, seed);
      blobs.set(name, bytes);
      storeBlobs.set(name, bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength));
    }

    const db = {
      secret: PG_SECRET,
      schema: {
        auth_sessions: ["id", "account_id", "token_hash", "revoked_at", "expires_at", "created_at"],
        accounts: ["id", "status", "created_at"],
        practice_sessions: [
          "id",
          "user_id",
          "highlight_clip_url",
          "improve_clip_url",
          "created_at",
          "updated_at",
        ],
      },
      tables: {
        auth_sessions: [
          {
            id: "sess-u1",
            account_id: USER1,
            token_hash: sha256Hex(TOKEN),
            revoked_at: null,
            expires_at: "2099-01-01T00:00:00",
            created_at: "2026-01-01T00:00:00",
          },
          {
            id: "sess-u2",
            account_id: USER2,
            token_hash: sha256Hex("clip-harness-other-account-token"),
            revoked_at: null,
            expires_at: "2099-01-01T00:00:00",
            created_at: "2026-01-01T00:00:00",
          },
        ],
        accounts: [
          { id: USER1, status: "active", created_at: "2026-01-01T00:00:00" },
          { id: USER2, status: "active", created_at: "2026-01-01T00:00:00" },
        ],
        practice_sessions: [
          {
            id: "ps-1",
            user_id: USER1,
            highlight_clip_url: "/api/clips/hi_u1.mp3",
            improve_clip_url: null,
            created_at: "2026-12-20T10:00:00",
            updated_at: "2026-12-20T10:00:00",
          },
          {
            id: "ps-2",
            user_id: USER1,
            highlight_clip_url: null,
            improve_clip_url: "/clips/imp_u1.mp3",
            created_at: "2026-12-20T10:05:00",
            updated_at: "2026-12-20T10:05:00",
          },
          {
            id: "ps-3",
            user_id: USER1,
            highlight_clip_url: "/api/clips/hi_u1.wav",
            improve_clip_url: null,
            created_at: "2026-12-20T10:10:00",
            updated_at: "2026-12-20T10:10:00",
          },
          {
            id: "ps-4",
            user_id: USER1,
            highlight_clip_url: "/clips/hi_legacy.wav",
            improve_clip_url: null,
            created_at: "2026-12-20T10:15:00",
            updated_at: "2026-12-20T10:15:00",
          },
          {
            id: "ps-5",
            user_id: USER1,
            highlight_clip_url: null,
            improve_clip_url: "/api/clips/imp_api.mp3",
            created_at: "2026-12-20T10:20:00",
            updated_at: "2026-12-20T10:20:00",
          },
          {
            id: "ps-6",
            user_id: USER1,
            highlight_clip_url: "/api/clips/missing_u1.mp3",
            improve_clip_url: null,
            created_at: "2026-12-20T10:25:00",
            updated_at: "2026-12-20T10:25:00",
          },
          {
            id: "ps-7",
            user_id: USER2,
            highlight_clip_url: "/api/clips/other_u2.mp3",
            improve_clip_url: null,
            created_at: "2026-12-20T10:30:00",
            updated_at: "2026-12-20T10:30:00",
          },
        ],
      },
    };

    const state = {
      stores: new Map([[STORE_NAME, storeBlobs]]),
      blobCalls: [],
      blobWrites: [],
      dbCalls: [],
      dbErrors: [],
    };
    globalThis.__ITALK_CLIP_TEST_STATE__ = state;
    globalThis.fetch = createFetchMock(state, db);

    // --- 3. Self-check the stub's Query surface, then load the handler ---
    const pgStub = await import(pathToFileURL(path.join(makersDir, "index.js")).href);
    const probe = pgStub.createClient(PG_URL, PG_SECRET).from("practice_sessions").select("id");
    for (const methodName of REQUIRED_QUERY_METHODS) {
      assert.equal(
        typeof probe[methodName],
        "function",
        "makers-pg stub is missing supported Query method ." + methodName + "()"
      );
    }
    assert.equal(probe.or, undefined, "makers-pg 0.0.2 stub must not expose .or()");
    assert.throws(
      () => probe.or("id.eq.1"),
      (error) => error instanceof TypeError && /or is not a function/.test(error.message),
      ".or() must throw TypeError like the real 0.0.2 package"
    );
    console.log(
      "[harness] makers-pg@0.0.2 stub self-check: " +
        REQUIRED_QUERY_METHODS.length +
        " Query methods present; .or absent (calling it throws TypeError)"
    );

    const handler = await import(pathToFileURL(copiedHandler).href);
    assert.equal(typeof handler.onRequestGet, "function", "handler must export onRequestGet");
    console.log("");

    // --- 4. Helpers bound to the loaded handler + fixtures ---
    function buildContext(filename, options = {}, method = "GET") {
      const {
        cookie = "italk_session=" + encodeURIComponent(TOKEN),
        headers = {},
        env = {},
      } = options;
      const requestHeaders = new Headers();
      if (cookie !== null && cookie !== undefined) requestHeaders.set("Cookie", cookie);
      for (const [key, value] of Object.entries(headers)) requestHeaders.set(key, String(value));
      const request = new Request(
        "https://app.clip-harness.test/api/clips/" + encodeURIComponent(filename),
        { method, headers: requestHeaders }
      );
      return {
        request,
        params: { filename },
        env: {
          ITALK_PG_URL: PG_URL,
          ITALK_PG_SECRET_KEY: PG_SECRET,
          ...env,
        },
      };
    }

    async function getClip(filename, options) {
      return handler.onRequestGet(buildContext(filename, options, "GET"));
    }

    async function headClip(filename, options) {
      assert.equal(typeof handler.onRequestHead, "function", "handler must export onRequestHead for HEAD probes");
      return handler.onRequestHead(buildContext(filename, options, "HEAD"));
    }

    async function expectStatus(response, expected, label) {
      if (response.status === expected) return;
      let detail = "";
      try {
        detail = await response.text();
      } catch {
        detail = "";
      }
      detail = String(detail)
        .replace(/[\u0000-\u001f\u007f]+/g, " ")
        .replace(/\s+/g, " ")
        .trim();
      if (detail.length > 240) detail = detail.slice(0, 240) + "...";
      assert.fail(
        (label ? label + ": " : "") +
          "expected HTTP " +
          expected +
          ", got " +
          response.status +
          (detail ? " (body: " + detail + ")" : "")
      );
    }

    function assertMediaType(response, expectedMime) {
      const raw = response.headers.get("content-type") || "";
      const mediaType = raw.split(";")[0].trim().toLowerCase();
      assert.equal(
        mediaType,
        expectedMime,
        'Content-Type: expected "' + expectedMime + '", got "' + raw + '"'
      );
    }

    function assertAcceptRanges(response, expected = "bytes") {
      const raw = response.headers.get("accept-ranges") || "";
      assert.equal(
        raw.trim().toLowerCase(),
        expected,
        'Accept-Ranges: expected "' + expected + '", got "' + raw + '"'
      );
    }

    async function expectAudioFull(response, blobName, expectedMime) {
      await expectStatus(response, 200);
      assertMediaType(response, expectedMime);
      assertAcceptRanges(response, "bytes");
      const expected = blobs.get(blobName);
      assert.ok(expected, "test bug: unknown blob " + blobName);
      const body = Buffer.from(await response.arrayBuffer());
      assert.equal(
        body.length,
        expected.length,
        "body length mismatch: expected " + expected.length + " bytes, got " + body.length
      );
      assert.ok(body.equals(expected), "response body must be byte-identical to stored blob " + blobName);
    }

    async function expectPartial(response, blobName, start, end, expectedMime) {
      const total = blobs.get(blobName).length;
      await expectStatus(response, 206);
      assert.equal(
        response.headers.get("content-range"),
        "bytes " + start + "-" + end + "/" + total,
        "Content-Range mismatch for " + blobName + " [" + start + "-" + end + "]"
      );
      assertMediaType(response, expectedMime);
      assertAcceptRanges(response, "bytes");
      const body = Buffer.from(await response.arrayBuffer());
      const expected = blobs.get(blobName).subarray(start, end + 1);
      assert.equal(
        body.length,
        expected.length,
        "partial body length mismatch: expected " + expected.length + " bytes, got " + body.length
      );
      assert.ok(
        body.equals(expected),
        "partial body must equal bytes " + start + "-" + end + " of " + blobName
      );
    }

    // --- 5. Test cases ---
    const tests = [];
    const test = (name, fn) => tests.push({ name, fn });

    test("01 highlight mp3 ownership -> 200 audio/mpeg, exact body, Accept-Ranges: bytes", async () => {
      const res = await getClip("hi_u1.mp3");
      await expectAudioFull(res, "hi_u1.mp3", "audio/mpeg");
    });

    test("02 improve_clip_url (/clips/ prefix) ownership -> 200 audio/mpeg", async () => {
      const res = await getClip("imp_u1.mp3");
      await expectAudioFull(res, "imp_u1.mp3", "audio/mpeg");
    });

    test("03 wav ownership -> 200 audio/wav", async () => {
      const res = await getClip("hi_u1.wav");
      await expectAudioFull(res, "hi_u1.wav", "audio/wav");
    });

    test("04 Range bytes=0-1 -> 206, Content-Range bytes 0-1/2048, 2 bytes", async () => {
      const res = await getClip("hi_u1.mp3", { headers: { Range: "bytes=0-1" } });
      await expectPartial(res, "hi_u1.mp3", 0, 1, "audio/mpeg");
    });

    test("05 Range bytes=100- -> 206 from byte 100 through EOF", async () => {
      const total = blobs.get("hi_u1.mp3").length;
      const res = await getClip("hi_u1.mp3", { headers: { Range: "bytes=100-" } });
      await expectPartial(res, "hi_u1.mp3", 100, total - 1, "audio/mpeg");
    });

    test("06 Range bytes=-100 -> 206 with the last 100 bytes", async () => {
      const total = blobs.get("hi_u1.mp3").length;
      const res = await getClip("hi_u1.mp3", { headers: { Range: "bytes=-100" } });
      await expectPartial(res, "hi_u1.mp3", total - 100, total - 1, "audio/mpeg");
    });

    test("07 Range bytes=99999- -> 416 with Content-Range bytes */2048", async () => {
      const total = blobs.get("hi_u1.mp3").length;
      const res = await getClip("hi_u1.mp3", { headers: { Range: "bytes=99999-" } });
      await expectStatus(res, 416);
      assert.equal(
        res.headers.get("content-range"),
        "bytes */" + total,
        '416 must include Content-Range: "bytes */' + total + '"'
      );
    });

    test("08 clip owned by another account -> 404 and blob is not read", async () => {
      const res = await getClip("other_u2.mp3");
      await expectStatus(res, 404);
      assert.equal(state.blobCalls.length, 0, "non-owner request must not reach pages-blob");
    });

    test("09 missing auth cookie -> 401 and no DB/blob access", async () => {
      const res = await getClip("hi_u1.mp3", { cookie: null });
      await expectStatus(res, 401);
      assert.equal(state.dbCalls.length, 0, "unauthenticated request must not query the database");
      assert.equal(state.blobCalls.length, 0, "unauthenticated request must not read the blob store");
    });

    test("10 invalid filenames (traversal, wrong extension, nested, empty) -> 404, no DB/blob access", async () => {
      for (const badName of ["../x.mp3", "x.txt", "sub/dir/x.mp3", "x.mp3.bak", ""]) {
        const dbBefore = state.dbCalls.length;
        const blobBefore = state.blobCalls.length;
        const res = await getClip(badName);
        const label = "filename " + JSON.stringify(badName);
        await expectStatus(res, 404, label);
        assert.equal(state.dbCalls.length, dbBefore, label + ": must be rejected before any DB query");
        assert.equal(state.blobCalls.length, blobBefore, label + ": must be rejected before any blob read");
      }
    });

    test("11 owned filename with missing blob -> 404", async () => {
      const res = await getClip("missing_u1.mp3");
      await expectStatus(res, 404);
      assert.ok(state.blobCalls.length >= 1, "ownership passed, so the handler should attempt a blob read");
      for (const call of state.blobCalls) {
        assert.equal(call.key, "missing_u1.mp3", "blob read should target the requested filename");
        assert.equal(call.store, STORE_NAME, "blob read should target store " + STORE_NAME);
      }
    });

    test("12 pages-blob store.get receives consistency:'strong' and type:'arrayBuffer'", async () => {
      const res = await getClip("hi_u1.mp3");
      await expectStatus(res, 200);
      await res.arrayBuffer();
      assert.ok(state.blobCalls.length >= 1, "handler never called pages-blob store.get");
      for (const call of state.blobCalls) {
        const optionsText = JSON.stringify(call.options);
        assert.equal(call.store, STORE_NAME, "store.get should use store " + STORE_NAME + ", got " + call.store);
        assert.equal(call.key, "hi_u1.mp3", "store.get should use the validated filename");
        assert.equal(
          call.options && call.options.type,
          "arrayBuffer",
          'store.get options.type must be "arrayBuffer"; got ' + optionsText
        );
        assert.equal(
          call.options && call.options.consistency,
          "strong",
          'store.get options.consistency must be "strong"; got ' + optionsText
        );
      }
    });

    test("13 malformed or multi-range Range header -> ignored, 200 full body", async () => {
      for (const range of ["bytes=0-1,5-6", "bytes=abc-def", "items=0-1"]) {
        const res = await getClip("hi_u1.mp3", { headers: { Range: range } });
        await expectAudioFull(res, "hi_u1.mp3", "audio/mpeg");
        assert.equal(
          res.headers.get("content-range"),
          null,
          "Range " +
            JSON.stringify(range) +
            " must fall back to a plain 200 without Content-Range, got " +
            res.headers.get("content-range")
        );
      }
    });

    test("14 legacy /clips/ prefix in highlight_clip_url -> 200 audio/wav", async () => {
      const res = await getClip("hi_legacy.wav");
      await expectAudioFull(res, "hi_legacy.wav", "audio/wav");
    });

    test("15 /api/clips/ prefix in improve_clip_url -> 200 audio/mpeg", async () => {
      const res = await getClip("imp_api.mp3");
      await expectAudioFull(res, "imp_api.mp3", "audio/mpeg");
    });

    test("16 blob exists but no practice_sessions row -> 404 and blob is not read", async () => {
      const res = await getClip("orphan.mp3");
      await expectStatus(res, 404);
      assert.equal(state.blobCalls.length, 0, "a blob without an owned session row must not be served");
    });

    test("17 HEAD probe wrapper -> 200 metadata headers, empty body", async () => {
      const res = await headClip("hi_u1.mp3");
      await expectStatus(res, 200);
      assertMediaType(res, "audio/mpeg");
      assertAcceptRanges(res, "bytes");
      assert.equal(
        res.headers.get("content-length"),
        String(blobs.get("hi_u1.mp3").length),
        "HEAD should advertise the full clip length"
      );
      const body = Buffer.from(await res.arrayBuffer());
      assert.equal(body.length, 0, "HEAD response must not include a body");
    });

    // --- 6. Run ---
    let passed = 0;
    let failed = 0;
    const failedNames = [];
    for (const { name, fn } of tests) {
      state.blobCalls.length = 0;
      state.blobWrites.length = 0;
      state.dbCalls.length = 0;
      state.dbErrors.length = 0;
      try {
        await fn();
        passed += 1;
        console.log("PASS  " + name);
      } catch (err) {
        failed += 1;
        failedNames.push(name);
        console.log("FAIL  " + name);
        const message = err instanceof Error ? err.name + ": " + err.message : String(err);
        for (const line of message.split("\n")) console.log("      " + line);
        if (state.dbErrors.length) {
          console.log("      database stub errors:");
          for (const dbErr of state.dbErrors) {
            console.log(
              "        HTTP " +
                dbErr.status +
                " " +
                dbErr.method +
                " " +
                dbErr.path +
                " -> " +
                JSON.stringify(dbErr.body)
            );
          }
        }
        if (state.blobCalls.length) {
          console.log("      pages-blob get calls: " + JSON.stringify(state.blobCalls));
        }
      }
    }

    console.log("");
    console.log("Summary: " + passed + " passed, " + failed + " failed (" + tests.length + " total)");
    if (failed > 0) {
      console.log("RESULT: FAIL");
      console.log("Failed cases:");
      for (const name of failedNames) console.log("  - " + name);
      process.exitCode = 1;
    } else {
      console.log("RESULT: PASS");
      process.exitCode = 0;
    }
  } finally {
    globalThis.fetch = originalFetch;
    delete globalThis.__ITALK_CLIP_TEST_STATE__;
    fs.rmSync(tempRoot, { recursive: true, force: true });
  }
}

await main();
