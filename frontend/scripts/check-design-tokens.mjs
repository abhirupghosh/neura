#!/usr/bin/env node
/**
 * Design-token guardrail.
 *
 * Fails (in --strict mode) when a component uses a raw Tailwind palette color
 * (`bg-emerald-500`, `text-zinc-600`) or an arbitrary color literal
 * (`bg-[#abc]`, `text-[rgb(...)]`) instead of a semantic token from
 * frontend/DESIGN.md / globals.css.
 *
 * Why: 103 of 387 components (734 usages) bypassed the token system. This keeps
 * it at zero so other design agents can't reintroduce direct colors.
 *
 * Usage:
 *   node scripts/check-design-tokens.mjs            # report only (exit 0)
 *   node scripts/check-design-tokens.mjs --strict   # exit 1 if any violations
 *   node scripts/check-design-tokens.mjs --max=120  # exit 1 if over a baseline
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("..", import.meta.url).pathname;
const SRC = join(ROOT, "src");

// Files where raw hex is legitimate (canvas strokes, color-picker inputs,
// the intentionally-bespoke login terminal). Keep this list short and reasoned.
const EXCEPTIONS = [
  "src/app/login/login-client.tsx", // bespoke terminal theme (DESIGN.md D4)
  "src/components/design-system/tokens/", // token editors literally edit hex
  "src/components/design-system/graph/", // SVG canvas stroke/fill literals
];

const PALETTES =
  "gray|zinc|slate|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const UTILS =
  "bg|text|border|ring|from|to|via|fill|stroke|divide|outline|placeholder|caret|accent|decoration|shadow|ring-offset";

const RAW_PALETTE = new RegExp(`\\b(?:${UTILS})-(?:${PALETTES})-[0-9]{2,3}\\b`, "g");
const ARBITRARY = new RegExp(`\\b(?:${UTILS})-\\[(?:#|rgb|hsl|oklch|oklab|lab)\\b`, "g");

function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const s = statSync(p);
    if (s.isDirectory()) {
      if (name === "node_modules" || name === "__tests__") continue;
      out.push(...walk(p));
    } else if (/\.tsx?$/.test(name) && !/\.test\.|\.stories\./.test(name)) {
      out.push(p);
    }
  }
  return out;
}

function isExcepted(rel) {
  return EXCEPTIONS.some((e) => rel === e || rel.startsWith(e));
}

const args = process.argv.slice(2);
const strict = args.includes("--strict");
const maxArg = args.find((a) => a.startsWith("--max="));
const max = maxArg ? Number(maxArg.split("=")[1]) : null;

const byToken = new Map();
const byFile = new Map();
let total = 0;

for (const file of walk(SRC)) {
  const rel = relative(ROOT, file);
  if (isExcepted(rel)) continue;
  const lines = readFileSync(file, "utf8").split("\n");
  lines.forEach((line, i) => {
    for (const re of [RAW_PALETTE, ARBITRARY]) {
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(line)) !== null) {
        total++;
        const tok = m[0];
        byToken.set(tok, (byToken.get(tok) || 0) + 1);
        if (!byFile.has(rel)) byFile.set(rel, []);
        byFile.get(rel).push({ line: i + 1, tok });
      }
    }
  });
}

const topTokens = [...byToken.entries()].sort((a, b) => b[1] - a[1]).slice(0, 20);
console.log(`\nDesign-token guardrail — ${total} raw color usages in ${byFile.size} files\n`);
if (total > 0) {
  console.log("Top offenders (token × count):");
  for (const [tok, n] of topTokens) console.log(`  ${String(n).padStart(4)}  ${tok}`);
  console.log("\nWorst files:");
  const worst = [...byFile.entries()].sort((a, b) => b[1].length - a[1].length).slice(0, 15);
  for (const [rel, hits] of worst) console.log(`  ${String(hits.length).padStart(4)}  ${rel}`);
  console.log("\nFix: replace raw colors with semantic tokens from frontend/DESIGN.md");
  console.log("(e.g. emerald-500 -> surface-success, zinc-600 -> muted-foreground).\n");
}

if (strict && total > 0) {
  console.error(`FAIL: --strict and ${total} violations present.`);
  process.exit(1);
}
if (max !== null && total > max) {
  console.error(`FAIL: ${total} violations exceeds baseline ${max} (ratchet only down).`);
  process.exit(1);
}
process.exit(0);
