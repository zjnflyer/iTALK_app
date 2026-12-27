/**
 * Static build script for Tencent Cloud EdgeOne Makers deployment.
 *
 * Copies the single-source-of-truth frontend from `prototype-py/app/static/`
 * into `./dist/` so EdgeOne CDN serves HTML/CSS/JS/SVG with zero cold start.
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

fs.rmSync(distDir, { recursive: true, force: true });
fs.mkdirSync(distStatic, { recursive: true });
fs.mkdirSync(distAdminDir, { recursive: true });

fs.cpSync(srcStatic, distStatic, { recursive: true });
fs.copyFileSync(path.join(srcStatic, "index.html"), path.join(distDir, "index.html"));
fs.copyFileSync(path.join(srcStatic, "admin.html"), path.join(distDir, "admin.html"));
fs.copyFileSync(path.join(srcStatic, "admin.html"), path.join(distAdminDir, "index.html"));

console.log(`Built EdgeOne static output in ${distDir}`);
