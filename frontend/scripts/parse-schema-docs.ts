#!/usr/bin/env tsx
/**
 * Parse the canonical `design_system_schema_v2.md` into a typed JSON
 * artifact the frontend can import at build time.
 *
 * Output: `frontend/src/lib/design-system/schema-docs.json`.
 * Schema: see `frontend/src/lib/design-system/schema-docs.ts`.
 *
 * Parsing strategy (tolerant, not strict — the doc is hand-written prose):
 *
 *   1. Split the markdown on top-level `## <N>. <table_name>` headers,
 *      where `<N>` may be a multi-part section number like `5.1`.
 *   2. For each section, capture the body and try to pull out
 *      `- **`field_name`** *(type, required|optional, ...)* — description`
 *      bullets. Variant formatting (italic outside bold, code-wrapped
 *      field names, missing constraint clauses) is tolerated.
 *   3. Emit one record per table; unknown columns become free-text in
 *      `body_md`.
 *
 * The script is fault-tolerant: a malformed bullet does not abort the run.
 */

import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, "..", "..");

// Source: canonical schema doc lives in the sibling design-system-schema repo.
// Fall back to env override so this script also works in CI / sandboxes.
const SOURCE_CANDIDATES = [
  process.env.DESIGN_SYSTEM_SCHEMA_MD,
  resolve(REPO_ROOT, "..", "design-system-schema", "design_system_schema_v2.md"),
  // Some checkouts have design-system-schema alongside neura.
  resolve(REPO_ROOT, "..", "..", "design-system-schema", "design_system_schema_v2.md"),
  "/home/abhirup/code/design-system-schema/design_system_schema_v2.md",
].filter(Boolean) as string[];

const OUTPUT = resolve(
  REPO_ROOT,
  "frontend",
  "src",
  "lib",
  "design-system",
  "schema-docs.json",
);

interface SchemaField {
  field_name: string;
  type: string;
  required: boolean;
  constraints: string[];
  description: string;
}

interface SchemaTable {
  table_name: string;
  section_number: string;
  anchor: string;
  body_md: string;
  fields: SchemaField[];
}

function slugify(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/**
 * Match a top-level table section header. Tolerates trailing parenthetical
 * notes like `*(NEW in v2)*` or `*(introduced in v2.1)*`.
 *
 * Examples that should match:
 *   `## 1. Design tokens`
 *   `## 2. Components (atoms)`
 *   `## 5.1 Why ordering moved out of this table`  (ignored — not a table)
 *   `## 9. Animations *(NEW in v2 — first-class reusable library)*`
 */
const SECTION_HEADER_RE = /^##\s+(\d+(?:\.\d+)?)\.\s+(.+?)\s*$/gm;

/**
 * Bullets of the form
 *   `- **\`field_name\`** *(type, required, ...)* — description`
 * with substantial variance: code-wrapping is optional, italic-wrapping
 * is optional, the em-dash separator can be ` — `, ` - `, or `: `.
 */
const FIELD_BULLET_RE =
  /^\s*-\s+\*\*`?([a-z_][a-z0-9_]*)`?\*\*\s*\*?\(([^)]*)\)\*?\s*[—\-:]\s*(.+)$/i;

function parseField(line: string): SchemaField | null {
  const m = line.match(FIELD_BULLET_RE);
  if (!m) return null;
  const fieldName = m[1].trim();
  const rawMeta = m[2].trim();
  const description = m[3].trim();
  const parts = rawMeta
    .split(",")
    .map((p) => p.trim())
    .filter(Boolean);
  const type = parts[0] ?? "unknown";
  const requiredFlag = parts.find((p) =>
    /^(required|optional)$/i.test(p),
  );
  const required = requiredFlag?.toLowerCase() === "required";
  const constraints = parts.slice(1).filter((p) => !/^(required|optional)$/i.test(p));
  return { field_name: fieldName, type, required, constraints, description };
}

/**
 * Names we recognise as table sections. Anything in `## N.` that isn't here
 * is captured for body_md but won't get a top-level entry. This keeps
 * exposition sections like "5.1 Why ordering moved" from polluting the
 * tables map.
 */
const KNOWN_TABLES: Record<string, string> = {
  "design tokens": "design_tokens",
  components: "components",
  sections: "sections",
  pages: "pages",
  screens: "screens",
  flows: "flows",
  prototypes: "prototypes",
  "block states": "block_states",
  "block_states": "block_states",
  animations: "animations",
  "block_animations": "block_animations",
  "state transitions": "state_transitions",
  "state_transitions": "state_transitions",
  actions: "actions",
  revisions: "revisions",
  "component_full": "component_full",
  "section_full": "section_full",
  "screen_full": "screen_full",
  "page_full": "page_full",
  "flow_full": "flow_full",
  "action sequences": "action_sequences",
  "action_sequences": "action_sequences",
  "sequence steps": "sequence_steps",
  "sequence_steps": "sequence_steps",
};

function normalizeTableName(title: string): string | null {
  const cleaned = title
    .replace(/\*+/g, "")
    .replace(/\([^)]*\)/g, "")
    .replace(/\s+\(.*$/, "")
    .trim();
  // Strip trailing " — ..." or " - ..." annotations.
  const head = cleaned.split(/[—\-]/)[0].trim().toLowerCase();
  if (KNOWN_TABLES[head]) return KNOWN_TABLES[head];
  // Sometimes the doc uses plural variants we haven't aliased.
  const singular = head.replace(/s$/, "");
  for (const [key, value] of Object.entries(KNOWN_TABLES)) {
    if (key === head || key === singular) return value;
  }
  // Materialized-view sections like "13. component_full" carry the table
  // name directly in the heading.
  const directHit = head.replace(/\s+/g, "_");
  if (Object.values(KNOWN_TABLES).includes(directHit)) return directHit;
  return null;
}

function locateSource(): string | null {
  for (const candidate of SOURCE_CANDIDATES) {
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

function parse(md: string): Record<string, SchemaTable> {
  // Extract version from the doc title line, if present.
  // Split into sections by ## heading.
  const headers: { number: string; title: string; index: number }[] = [];
  let m: RegExpExecArray | null;
  while ((m = SECTION_HEADER_RE.exec(md)) !== null) {
    headers.push({ number: m[1], title: m[2], index: m.index });
  }

  const tables: Record<string, SchemaTable> = {};
  for (let i = 0; i < headers.length; i++) {
    const cur = headers[i];
    const next = headers[i + 1];
    const body = md
      .slice(cur.index, next ? next.index : md.length)
      .replace(/^.*\n/, "")
      .trim();
    const tableName = normalizeTableName(cur.title);
    if (!tableName) continue;

    const fields: SchemaField[] = [];
    for (const line of body.split("\n")) {
      const field = parseField(line);
      if (field) fields.push(field);
    }

    tables[tableName] = {
      table_name: tableName,
      section_number: cur.number,
      anchor: slugify(`${cur.number}-${cur.title}`),
      body_md: body,
      fields,
    };
  }
  return tables;
}

function extractSchemaVersion(md: string): string {
  const m = md.match(/Schema\s+[—-]\s+v?([0-9.]+)/i);
  return m ? `v${m[1]}` : "unknown";
}

function main(): void {
  const source = locateSource();
  if (!source) {
    // CI builds, Railway deploys, and dev machines without the sibling
    // design-system-schema repo do not have the markdown source. The
    // committed schema-docs.json is the fallback — if it exists, exit 0
    // so `next dev`/`next build` can proceed against the last known good
    // artifact. Only fail hard when both are missing (genuine bootstrap).
    if (existsSync(OUTPUT)) {
      // eslint-disable-next-line no-console
      console.warn(
        `[parse-schema-docs] source markdown not found; using committed ${OUTPUT}. ` +
          `Tried: ${SOURCE_CANDIDATES.join(", ")}. ` +
          `Clone abhirupghosh/design-system-schema as a sibling directory to regenerate.`,
      );
      return;
    }
    throw new Error(
      `Could not find design_system_schema_v2.md and no fallback ${OUTPUT} exists. ` +
        `Tried: ${SOURCE_CANDIDATES.join(", ")}`,
    );
  }
  const md = readFileSync(source, "utf-8");
  const tables = parse(md);
  const out = {
    schema_version: extractSchemaVersion(md),
    generated_at: new Date().toISOString(),
    source_file: source,
    tables,
  };
  writeFileSync(OUTPUT, JSON.stringify(out, null, 2) + "\n", "utf-8");
  const totalFields = Object.values(tables).reduce(
    (sum, t) => sum + t.fields.length,
    0,
  );
  // eslint-disable-next-line no-console
  console.log(
    `[parse-schema-docs] wrote ${Object.keys(tables).length} tables ` +
      `(${totalFields} fields) from ${source} → ${OUTPUT}`,
  );
}

main();

// Avoid TS thinking this is a non-module.
export {};
// Silence unused-import warning when `join` isn't referenced in some builds.
void join;
