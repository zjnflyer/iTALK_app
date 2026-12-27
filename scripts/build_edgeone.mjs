/**
 * Static + Python bundle build script for Tencent Cloud EdgeOne Makers deployment.
 *
 * 1. Copies the single-source-of-truth frontend from `prototype-py/app/static/`
 *    into `./dist/` so EdgeOne CDN serves HTML/CSS/JS/SVG with zero cold start.
 * 2. Packages `model_selection.py` and `prototype-py/app/*.py` into
 *    `cloud-functions/api/_italk_bundle.zip` (STORE mode, zero dependencies) so
 *    Python Cloud Functions can import `app.*` via built-in `zipimport` even if
 *    EdgeOne isolates `./cloud-functions/` from the rest of the repo.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..");
const srcStatic = path.join(repoRoot, "prototype-py", "app", "static");
const distDir = path.join(repoRoot, "dist");
const distStatic = path.join(distDir, "static");
const distAdminDir = path.join(distDir, "admin");

// 1. Static assets -> dist/
fs.rmSync(distDir, { recursive: true, force: true });
fs.mkdirSync(distStatic, { recursive: true });
fs.mkdirSync(distAdminDir, { recursive: true });

fs.cpSync(srcStatic, distStatic, { recursive: true });
fs.copyFileSync(path.join(srcStatic, "index.html"), path.join(distDir, "index.html"));
fs.copyFileSync(path.join(srcStatic, "admin.html"), path.join(distDir, "admin.html"));
fs.copyFileSync(path.join(srcStatic, "admin.html"), path.join(distAdminDir, "index.html"));

// 2. Pure-Node CRC32 + STORE-mode ZIP writer for Python backend bundle
const CRC_TABLE = new Uint32Array(256);
for (let n = 0; n < 256; n++) {
  let c = n;
  for (let k = 0; k < 8; k++) {
    c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  }
  CRC_TABLE[n] = c >>> 0;
}

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function buildStoreZip(entries) {
  const localParts = [];
  const centralParts = [];
  let offset = 0;

  for (const { name, data } of entries) {
    const nameBuf = Buffer.from(name, "utf8");
    const sum = crc32(data);
    const size = data.length;

    const lfh = Buffer.alloc(30 + nameBuf.length);
    lfh.writeUInt32LE(0x04034b50, 0);
    lfh.writeUInt16LE(20, 4); // version needed
    lfh.writeUInt16LE(0, 6); // flags
    lfh.writeUInt16LE(0, 8); // method: STORE
    lfh.writeUInt16LE(0, 10); // mod time
    lfh.writeUInt16LE(0, 12); // mod date
    lfh.writeUInt32LE(sum, 14);
    lfh.writeUInt32LE(size, 18);
    lfh.writeUInt32LE(size, 22);
    lfh.writeUInt16LE(nameBuf.length, 26);
    lfh.writeUInt16LE(0, 28);
    nameBuf.copy(lfh, 30);

    const cdh = Buffer.alloc(46 + nameBuf.length);
    cdh.writeUInt32LE(0x02014b50, 0);
    cdh.writeUInt16LE(20, 4);
    cdh.writeUInt16LE(20, 6);
    cdh.writeUInt16LE(0, 8);
    cdh.writeUInt16LE(0, 10);
    cdh.writeUInt16LE(0, 12);
    cdh.writeUInt16LE(0, 14);
    cdh.writeUInt32LE(sum, 16);
    cdh.writeUInt32LE(size, 20);
    cdh.writeUInt32LE(size, 24);
    cdh.writeUInt16LE(nameBuf.length, 28);
    cdh.writeUInt16LE(0, 30);
    cdh.writeUInt16LE(0, 32);
    cdh.writeUInt16LE(0, 34);
    cdh.writeUInt16LE(0, 36);
    cdh.writeUInt32LE(0, 38);
    cdh.writeUInt32LE(offset, 42);
    nameBuf.copy(cdh, 46);

    localParts.push(lfh, data);
    centralParts.push(cdh);
    offset += lfh.length + size;
  }

  const centralBuf = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(centralBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, centralBuf, eocd]);
}

const pyAppDir = path.join(repoRoot, "prototype-py", "app");
const zipEntries = [
  {
    name: "model_selection.py",
    data: fs.readFileSync(path.join(repoRoot, "model_selection.py")),
  },
];
for (const entry of fs.readdirSync(pyAppDir, { withFileTypes: true })) {
  if (entry.isFile() && entry.name.endsWith(".py")) {
    zipEntries.push({
      name: `app/${entry.name}`,
      data: fs.readFileSync(path.join(pyAppDir, entry.name)),
    });
  }
}

const bundlePath = path.join(repoRoot, "cloud-functions", "api", "_italk_bundle.zip");
fs.mkdirSync(path.dirname(bundlePath), { recursive: true });
const zipBuf = buildStoreZip(zipEntries);
fs.writeFileSync(bundlePath, zipBuf);

console.log(`Built EdgeOne static output in ${distDir}`);
console.log(`Bundled ${zipEntries.length} Python files (${zipBuf.length} bytes) -> ${bundlePath}`);
