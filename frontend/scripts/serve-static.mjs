// Minimal static server for the exported site (used by Playwright and local previews).
// Usage: node scripts/serve-static.mjs [dir=out] [port=4173]
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { extname, join, normalize, resolve } from "node:path";

const root = resolve(process.argv[2] ?? "out");
const port = Number(process.argv[3] ?? 4173);
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".txt": "text/plain; charset=utf-8", ".svg": "image/svg+xml",
  ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2" };

async function find(p) {
  for (const c of [p, join(p, "index.html"), `${p}.html`]) {
    try { if ((await stat(c)).isFile()) return c; } catch { /* try next */ }
  }
  return null;
}

createServer(async (req, res) => {
  const path = decodeURIComponent(new URL(req.url ?? "/", "http://x").pathname);
  const target = normalize(join(root, path));
  if (!target.startsWith(root)) { res.writeHead(403).end(); return; }
  const file = (await find(target)) ?? join(root, "404.html");
  const body = await readFile(file).catch(() => null);
  if (!body) { res.writeHead(404).end("not found"); return; }
  res.writeHead(file.endsWith("404.html") && !target.endsWith("404.html") ? 404 : 200,
    { "Content-Type": TYPES[extname(file)] ?? "application/octet-stream" });
  res.end(body);
}).listen(port, () => console.log(`serving ${root} on http://localhost:${port}`));
