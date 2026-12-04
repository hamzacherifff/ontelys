// Next 16 static export writes RSC segment payloads as `__next.<seg>/__PAGE__.txt` while the client
// prefetches `__next.<seg>.__PAGE__.txt`. Plain static hosts don't rewrite, so copy each file to the
// flat name the client requests. Idempotent; runs after `next build`.
import { copyFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

function walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (!statSync(p).isDirectory()) continue;
    if (name.startsWith("__next.")) {
      for (const f of readdirSync(p)) {
        const src = join(p, f);
        if (statSync(src).isFile()) copyFileSync(src, join(dir, `${name}.${f}`));
      }
    }
    walk(p);
  }
}
walk("out");
