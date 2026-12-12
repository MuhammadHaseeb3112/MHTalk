// Writes .br and .gz copies of the built text assets (dist/), at maximum
// compression, once at build time. Caddy's `file_server { precompressed }`
// then sends them as-is instead of compressing on every request.
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { brotliCompressSync, constants, gzipSync } from "node:zlib";

const root = process.argv[2] || "dist";
const TEXT = /\.(js|mjs|css|html|svg|json|webmanifest|txt|map)$/;
let files = 0;
let saved = 0;

function walk(dir) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) walk(path);
    else if (TEXT.test(name) && statSync(path).size > 1024) {
      const data = readFileSync(path);
      const br = brotliCompressSync(data, { params: { [constants.BROTLI_PARAM_QUALITY]: 11 } });
      const gz = gzipSync(data, { level: 9 });
      writeFileSync(`${path}.br`, br);
      writeFileSync(`${path}.gz`, gz);
      files += 1;
      saved += data.length - br.length;
    }
  }
}

walk(root);
console.log(`precompressed ${files} files (brotli saves ${(saved / 1024).toFixed(0)} KB)`);
