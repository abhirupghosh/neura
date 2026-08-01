#!/usr/bin/env tsx
/**
 * Design-token sync pipeline.
 *
 * Pulls every `status='approved'` row out of the canonical `design_tokens`
 * table in the Neura design-system Postgres DB and renders two artifacts
 * that the frontend consumes at build time:
 *
 *   1. `frontend/src/styles/tokens.generated.css`
 *      - Plain CSS custom properties scoped to `:root`, grouped by family.
 *      - A Tailwind v4 `@theme inline { ... }` block at the top exposes a
 *        curated subset of those vars as theme keys (so designers can write
 *        `bg-primary`, `text-accent`, etc. without restating the var name).
 *
 *   2. `frontend/src/styles/tokens.generated.json`
 *      - Flat manifest: `[{family, name, css_var, value, status}, ...]`.
 *      - Read by `useTokensByFamily` as a build-time fallback when the live
 *        API returns empty (today's production case).
 *
 * Connection — IMPORTANT:
 *
 *   The script reads from `DESIGN_SYSTEM_DATABASE_URL` (root `.env.local`,
 *   gitignored — `frontend/.env.local` is checked-in and must NOT be used).
 *   It expects the URL to use the **`design_system_reader`** role per
 *   `docs/AGENT_DB_GUIDE.md`. The role is read-only; the script never writes.
 *
 * Operating modes:
 *
 *   - **Empty table (today)**: writes a CSS stub with a header comment
 *     explaining the table is empty and exits 0. The frontend's
 *     `@import "../styles/tokens.generated.css"` keeps compiling.
 *
 *   - **Populated**: groups rows by family, transforms each per the family's
 *     JSON value shape (see "Per-family value transformation" below),
 *     emits the CSS + JSON, prints a summary.
 *
 *   - **Connection failure**: logs the error, writes the empty stub anyway,
 *     and exits 0 — never blocks the frontend build.
 *
 * Per-family value transformation:
 *
 *   color      {l, c, h, a, hex_fallback}  →  `oklch(l c h / a)` (alpha if <1).
 *              The schema doc shows `{hex, rgb, hsl}`; the script tolerates
 *              both for forward compatibility but prefers OKLCH.
 *   spacing    {px, rem?}                  →  `<px>px` (rem-only also OK)
 *   typography {family, size_px, weight, line_height, letter_spacing}
 *                                          →  4–5 vars per token name
 *   radius     {px}                        →  `<px>px`
 *   shadow     {layers:[{x,y,blur,spread,color,inset?}]} OR top-level
 *                                          →  comma-joined `box-shadow` value
 *   motion     {duration_ms, easing}       →  `--motion-{name}-duration` + `-easing`
 *   opacity    {value}                     →  bare number
 *   z_index    {value}                     →  bare integer
 *   breakpoint {min_px, max_px?}           →  `<min>px` (+ optional `-max`)
 *   icon       (no CSS — JSON manifest only)
 *
 * Naming: token `name='accent.primary'` → CSS var `--color-accent-primary`.
 * Dots, slashes, underscores, spaces all collapse to a single hyphen.
 *
 * Run manually:
 *
 *   cd frontend && npm run sync-design-tokens
 *
 * This is NOT wired into `dev` or `build` — build-time DB connections are
 * brittle. Same reasoning that removed `build:schema-docs` from `build`.
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { Client } from "pg";

const __dirname = dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = resolve(__dirname, "..");
const REPO_ROOT = resolve(FRONTEND_ROOT, "..");

const CSS_OUTPUT = resolve(FRONTEND_ROOT, "src", "styles", "tokens.generated.css");
const JSON_OUTPUT = resolve(FRONTEND_ROOT, "src", "styles", "tokens.generated.json");

// Token families exactly as defined in the schema. Anything outside this set
// is logged and skipped — we never silently invent a new family.
const KNOWN_FAMILIES = new Set([
  "color",
  "spacing",
  "typography",
  "radius",
  "shadow",
  "motion",
  "opacity",
  "z_index",
  "breakpoint",
  "icon",
]);

// Curated mapping from CSS vars to Tailwind v4 theme keys. Only a small,
// stable subset is exposed via `@theme inline` — designers can still read
// any var directly via `var(--token-name)` if they need a long-tail token.
const TAILWIND_THEME_MAPS: Array<{
  family: string;
  prefix: string; // CSS var prefix, e.g. "--color-"
  themePrefix: string; // Tailwind theme prefix, e.g. "--color-"
}> = [
  { family: "color", prefix: "--color-", themePrefix: "--color-" },
  { family: "spacing", prefix: "--spacing-", themePrefix: "--spacing-" },
  { family: "radius", prefix: "--radius-", themePrefix: "--radius-" },
  { family: "shadow", prefix: "--shadow-", themePrefix: "--shadow-" },
];

interface TokenRow {
  family: string;
  name: string;
  value: unknown;
  status: string;
}

interface ManifestEntry {
  family: string;
  name: string;
  css_var: string | null; // null for `icon` family
  value: unknown;
  status: string;
}

interface EmittedVar {
  css_var: string;
  css_value: string;
  comment?: string;
}

interface FamilyEmission {
  family: string;
  vars: EmittedVar[];
  manifest: ManifestEntry[];
}

// ---------- Helpers ----------

/** Convert a token name into a kebab-case CSS-safe slug. */
function kebabName(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function parseValueJson(raw: unknown): Record<string, unknown> | unknown[] | null {
  // pg automatically parses jsonb into JS values, but tolerate strings too.
  if (raw == null) return null;
  if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw);
      return parsed;
    } catch {
      return null;
    }
  }
  if (isPlainObject(raw) || Array.isArray(raw)) {
    return raw;
  }
  return null;
}

// ---------- Per-family transformers ----------

function transformColor(name: string, value: Record<string, unknown>): EmittedVar | null {
  const cssVar = `--color-${kebabName(name)}`;

  // Preferred shape: {l, c, h, a, hex_fallback} (OKLCH).
  if (
    typeof value.l === "number" &&
    typeof value.c === "number" &&
    typeof value.h === "number"
  ) {
    const alpha = typeof value.a === "number" ? value.a : 1;
    const hexFallback = typeof value.hex_fallback === "string" ? value.hex_fallback : null;
    const oklch =
      alpha < 1
        ? `oklch(${value.l} ${value.c} ${value.h} / ${alpha})`
        : `oklch(${value.l} ${value.c} ${value.h})`;
    return {
      css_var: cssVar,
      css_value: oklch,
      comment: hexFallback ? `fallback ${hexFallback}` : undefined,
    };
  }

  // Legacy shape: {hex, rgb, hsl} (per schema doc § 1.1).
  if (typeof value.hex === "string") {
    return { css_var: cssVar, css_value: value.hex };
  }

  return null;
}

function transformSpacing(name: string, value: Record<string, unknown>): EmittedVar | null {
  const cssVar = `--spacing-${kebabName(name)}`;
  if (typeof value.px === "number") {
    return { css_var: cssVar, css_value: `${value.px}px` };
  }
  if (typeof value.rem === "number") {
    return { css_var: cssVar, css_value: `${value.rem}rem` };
  }
  return null;
}

function transformRadius(name: string, value: Record<string, unknown>): EmittedVar | null {
  const cssVar = `--radius-${kebabName(name)}`;
  if (typeof value.px === "number") {
    return { css_var: cssVar, css_value: `${value.px}px` };
  }
  return null;
}

function transformOpacity(name: string, value: Record<string, unknown>): EmittedVar | null {
  const cssVar = `--opacity-${kebabName(name)}`;
  if (typeof value.value === "number") {
    return { css_var: cssVar, css_value: String(value.value) };
  }
  return null;
}

function transformZIndex(name: string, value: Record<string, unknown>): EmittedVar | null {
  const cssVar = `--z-${kebabName(name)}`;
  if (typeof value.value === "number") {
    return { css_var: cssVar, css_value: String(Math.round(value.value)) };
  }
  return null;
}

function transformBreakpoint(name: string, value: Record<string, unknown>): EmittedVar[] {
  const slug = kebabName(name);
  const out: EmittedVar[] = [];
  if (typeof value.min_px === "number") {
    out.push({ css_var: `--breakpoint-${slug}-min`, css_value: `${value.min_px}px` });
  }
  if (typeof value.max_px === "number") {
    out.push({ css_var: `--breakpoint-${slug}-max`, css_value: `${value.max_px}px` });
  }
  return out;
}

function transformMotion(name: string, value: Record<string, unknown>): EmittedVar[] {
  const slug = kebabName(name);
  const out: EmittedVar[] = [];
  if (typeof value.duration_ms === "number") {
    out.push({
      css_var: `--motion-${slug}-duration`,
      css_value: `${value.duration_ms}ms`,
    });
  }
  if (typeof value.easing === "string") {
    out.push({ css_var: `--motion-${slug}-easing`, css_value: value.easing });
  }
  return out;
}

function transformTypography(name: string, value: Record<string, unknown>): EmittedVar[] {
  const slug = kebabName(name);
  const out: EmittedVar[] = [];
  if (typeof value.family === "string") {
    out.push({ css_var: `--font-family-${slug}`, css_value: value.family });
  }
  if (typeof value.size_px === "number") {
    out.push({ css_var: `--font-size-${slug}`, css_value: `${value.size_px}px` });
  } else if (typeof value.size === "string") {
    out.push({ css_var: `--font-size-${slug}`, css_value: value.size });
  }
  if (typeof value.weight === "number" || typeof value.weight === "string") {
    out.push({ css_var: `--font-weight-${slug}`, css_value: String(value.weight) });
  }
  if (typeof value.line_height === "number" || typeof value.line_height === "string") {
    out.push({
      css_var: `--line-height-${slug}`,
      css_value: String(value.line_height),
    });
  }
  if (typeof value.letter_spacing === "string" || typeof value.letter_spacing === "number") {
    out.push({
      css_var: `--letter-spacing-${slug}`,
      css_value: String(value.letter_spacing),
    });
  }
  return out;
}

function transformShadow(name: string, value: Record<string, unknown>): EmittedVar | null {
  const cssVar = `--shadow-${kebabName(name)}`;

  // Multi-layer shape: {layers: [{x,y,blur,spread,color,inset?}, ...]}.
  const layers = Array.isArray(value.layers) ? (value.layers as unknown[]) : null;

  // Single-layer top-level shape (schema doc § 1.1).
  const single =
    layers == null && typeof value.x === "number" && typeof value.y === "number"
      ? [value]
      : layers;

  if (!single || single.length === 0) return null;

  const parts: string[] = [];
  for (const raw of single) {
    if (!isPlainObject(raw)) continue;
    const x = typeof raw.x === "number" ? raw.x : 0;
    const y = typeof raw.y === "number" ? raw.y : 0;
    const blur = typeof raw.blur === "number" ? raw.blur : 0;
    const spread = typeof raw.spread === "number" ? raw.spread : 0;
    const color = typeof raw.color === "string" ? raw.color : "rgba(0,0,0,0.1)";
    const inset = raw.inset === true ? "inset " : "";
    parts.push(`${inset}${x}px ${y}px ${blur}px ${spread}px ${color}`);
  }
  if (parts.length === 0) return null;
  return { css_var: cssVar, css_value: parts.join(", ") };
}

// ---------- Row processor ----------

function processRow(row: TokenRow, log: (msg: string) => void): {
  vars: EmittedVar[];
  manifest: ManifestEntry;
} {
  const parsed = parseValueJson(row.value);
  const empty = { vars: [] as EmittedVar[] };

  if (!isPlainObject(parsed) && !Array.isArray(parsed)) {
    log(
      `  skip ${row.family}/${row.name}: value is not a JSON object (got ${typeof row.value})`,
    );
    return {
      ...empty,
      manifest: {
        family: row.family,
        name: row.name,
        css_var: null,
        value: row.value,
        status: row.status,
      },
    };
  }

  const value = parsed as Record<string, unknown>;
  let vars: EmittedVar[] = [];

  try {
    switch (row.family) {
      case "color": {
        const v = transformColor(row.name, value);
        if (v) vars = [v];
        break;
      }
      case "spacing": {
        const v = transformSpacing(row.name, value);
        if (v) vars = [v];
        break;
      }
      case "radius": {
        const v = transformRadius(row.name, value);
        if (v) vars = [v];
        break;
      }
      case "opacity": {
        const v = transformOpacity(row.name, value);
        if (v) vars = [v];
        break;
      }
      case "z_index": {
        const v = transformZIndex(row.name, value);
        if (v) vars = [v];
        break;
      }
      case "breakpoint":
        vars = transformBreakpoint(row.name, value);
        break;
      case "motion":
        vars = transformMotion(row.name, value);
        break;
      case "typography":
        vars = transformTypography(row.name, value);
        break;
      case "shadow": {
        const v = transformShadow(row.name, value);
        if (v) vars = [v];
        break;
      }
      case "icon":
        // Icons don't get CSS vars; they live in the JSON manifest only.
        break;
      default:
        log(`  skip ${row.family}/${row.name}: unknown family`);
    }
  } catch (err) {
    log(
      `  skip ${row.family}/${row.name}: transformer threw ${err instanceof Error ? err.message : String(err)}`,
    );
    vars = [];
  }

  if (vars.length === 0 && row.family !== "icon") {
    log(
      `  skip ${row.family}/${row.name}: value did not match expected shape (${JSON.stringify(value)})`,
    );
  }

  const primaryVar = vars[0]?.css_var ?? null;
  return {
    vars,
    manifest: {
      family: row.family,
      name: row.name,
      css_var: primaryVar,
      value: row.value,
      status: row.status,
    },
  };
}

// ---------- Renderers ----------

function renderEmptyStub(timestamp: string): string {
  return [
    `/* generated by frontend/scripts/sync-design-tokens.ts at ${timestamp} */`,
    `/* design_tokens table is empty — no tokens have been seeded yet */`,
    `/* run \`npm run sync-design-tokens\` after seeding to populate */`,
    ``,
  ].join("\n");
}

function renderCss(
  emissions: FamilyEmission[],
  timestamp: string,
  totalTokens: number,
): string {
  const lines: string[] = [
    `/* generated by frontend/scripts/sync-design-tokens.ts at ${timestamp} */`,
    `/* ${totalTokens} approved design tokens across ${emissions.length} families */`,
    `/* DO NOT EDIT — re-run \`npm run sync-design-tokens\` to regenerate */`,
    ``,
    `/* Tailwind v4 theme exposure.`,
    ` * Maps a curated subset of the CSS vars below to Tailwind theme keys`,
    ` * so designers can write \`bg-<token>\`, \`text-<token>\`, etc. directly.`,
    ` * Convention: color/spacing/radius/shadow are exposed; the rest remain`,
    ` * accessible via \`var(--token-name)\`. */`,
  ];

  // Collect theme entries.
  const themeEntries: string[] = [];
  for (const map of TAILWIND_THEME_MAPS) {
    const fam = emissions.find((e) => e.family === map.family);
    if (!fam) continue;
    for (const v of fam.vars) {
      if (!v.css_var.startsWith(map.prefix)) continue;
      const themeKey = v.css_var.replace(map.prefix, map.themePrefix);
      themeEntries.push(`  ${themeKey}: var(${v.css_var});`);
    }
  }

  lines.push(`@theme inline {`);
  for (const entry of themeEntries) lines.push(entry);
  lines.push(`}`);
  lines.push(``);

  lines.push(`:root {`);
  for (const fam of emissions) {
    if (fam.vars.length === 0) continue;
    lines.push(`  /* ---- ${fam.family} ---- */`);
    for (const v of fam.vars) {
      const comment = v.comment ? ` /* ${v.comment} */` : "";
      lines.push(`  ${v.css_var}: ${v.css_value};${comment}`);
    }
    lines.push(``);
  }
  lines.push(`}`);
  lines.push(``);

  return lines.join("\n");
}

// ---------- Main ----------

async function main(): Promise<void> {
  const startedAt = new Date();
  const timestamp = startedAt.toISOString();
  const log = (msg: string) => console.error(msg);

  const databaseUrl = process.env.DESIGN_SYSTEM_DATABASE_URL;

  // Ensure output directory exists.
  mkdirSync(dirname(CSS_OUTPUT), { recursive: true });

  if (!databaseUrl) {
    log(
      `DESIGN_SYSTEM_DATABASE_URL not set — emitting empty stub. Set the env var in ${resolve(REPO_ROOT, ".env.local")} (NOT frontend/.env.local).`,
    );
    writeFileSync(CSS_OUTPUT, renderEmptyStub(timestamp), "utf-8");
    writeFileSync(JSON_OUTPUT, "[]\n", "utf-8");
    log(`Wrote empty stub → ${CSS_OUTPUT}`);
    return;
  }

  let rows: TokenRow[] = [];

  const client = new Client({
    connectionString: databaseUrl,
    // Railway public host requires TLS; the driver figures it out, but be
    // explicit about not verifying cert chain so the script also works
    // against staging databases with self-signed certs.
    ssl: { rejectUnauthorized: false },
    statement_timeout: 30_000,
  });

  try {
    await client.connect();

    // ADR-0027: post-unification the design-system tables live in the
    // `design_system` schema of the main app DB. Postgres skips schemas
    // that don't exist, so this is a no-op against the legacy standalone
    // database (tables in `public`).
    await client.query("SET search_path TO design_system, public");

    // The schema doc and TS types declare a `status` column on design_tokens,
    // but the live production schema (Railway, May 2026) does not have one.
    // We probe information_schema and adapt: if the column exists, filter to
    // `status='approved'` (the canonical agent-trusted set); otherwise pull
    // every row and tag each as 'approved' in the manifest so downstream
    // consumers see a consistent shape. The script never aborts on a missing
    // optional column — it just adjusts the query.
    const statusProbe = await client.query<{ exists: boolean }>(
      `SELECT EXISTS (
         SELECT 1 FROM information_schema.columns
         WHERE table_name = 'design_tokens' AND column_name = 'status'
           AND table_schema IN ('design_system', 'public')
       ) AS exists`,
    );
    const hasStatus = statusProbe.rows[0]?.exists === true;

    const sql = hasStatus
      ? `SELECT family::text AS family, name, value, status::text AS status
         FROM design_tokens
         WHERE status = 'approved'
         ORDER BY family, name`
      : `SELECT family::text AS family, name, value, 'approved'::text AS status
         FROM design_tokens
         ORDER BY family, name`;

    if (!hasStatus) {
      log(
        `design_tokens has no \`status\` column on this DB — treating every row as approved.`,
      );
    }

    const result = await client.query<TokenRow>(sql);
    rows = result.rows;
  } catch (err) {
    log(
      `Failed to query design_tokens: ${err instanceof Error ? err.message : String(err)}`,
    );
    log(`Emitting empty stub so the frontend build still succeeds.`);
    writeFileSync(CSS_OUTPUT, renderEmptyStub(timestamp), "utf-8");
    writeFileSync(JSON_OUTPUT, "[]\n", "utf-8");
    return;
  } finally {
    await client.end().catch(() => {});
  }

  if (rows.length === 0) {
    log(`design_tokens table is empty (0 approved rows). Writing stub.`);
    writeFileSync(CSS_OUTPUT, renderEmptyStub(timestamp), "utf-8");
    writeFileSync(JSON_OUTPUT, "[]\n", "utf-8");
    log(`Wrote empty stub → ${CSS_OUTPUT}`);
    return;
  }

  log(`Fetched ${rows.length} approved tokens. Transforming…`);

  // Group by family preserving the SQL ORDER BY family, name ordering.
  const byFamily = new Map<string, FamilyEmission>();
  const manifest: ManifestEntry[] = [];
  let skipped = 0;

  for (const row of rows) {
    if (!KNOWN_FAMILIES.has(row.family)) {
      log(`  skip ${row.family}/${row.name}: unknown family (not in 10-family schema)`);
      skipped += 1;
      continue;
    }
    const processed = processRow(row, log);
    manifest.push(processed.manifest);
    if (processed.vars.length === 0) {
      if (row.family !== "icon") skipped += 1;
      continue;
    }
    let fam = byFamily.get(row.family);
    if (!fam) {
      fam = { family: row.family, vars: [], manifest: [] };
      byFamily.set(row.family, fam);
    }
    fam.vars.push(...processed.vars);
    fam.manifest.push(processed.manifest);
  }

  const emissions = Array.from(byFamily.values());
  const totalVars = emissions.reduce((acc, f) => acc + f.vars.length, 0);

  const css = renderCss(emissions, timestamp, rows.length);
  const json = JSON.stringify(manifest, null, 2) + "\n";

  writeFileSync(CSS_OUTPUT, css, "utf-8");
  writeFileSync(JSON_OUTPUT, json, "utf-8");

  const cssBytes = Buffer.byteLength(css, "utf-8");
  const jsonBytes = Buffer.byteLength(json, "utf-8");

  console.log(
    `Synced ${rows.length} tokens across ${emissions.length} families → ` +
      `tokens.generated.css (${cssBytes} bytes, ${totalVars} vars), ` +
      `tokens.generated.json (${jsonBytes} bytes)` +
      (skipped > 0 ? ` — ${skipped} skipped (see stderr)` : ""),
  );
}

main().catch((err) => {
  console.error("sync-design-tokens crashed:", err);
  process.exit(1);
});
