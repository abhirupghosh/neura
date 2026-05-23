/**
 * Typed loader for the build-time-generated `schema-docs.json` artifact.
 * The generator is `frontend/scripts/parse-schema-docs.ts`; it reads the
 * canonical `design_system_schema_v2.md` and emits one record per
 * top-level table section with inline field definitions extracted from
 * the prose.
 *
 * Consumers (the Docs lens, plus tooltip overlays on the Inspector and
 * Table lenses) import the JSON synchronously — the bundler inlines it.
 */

import raw from "./schema-docs.json";

export interface SchemaField {
  /** Column / field name (snake_case, matches Postgres). */
  field_name: string;
  /** Free-text type hint as written in the doc ("UUID", "string", "JSON", …). */
  type: string;
  /** True when the doc marks the field as `required`. */
  required: boolean;
  /** Trailing constraint hints ("FK", "unique", "default generated", …). */
  constraints: string[];
  /** Sentence-level description from the bullet. */
  description: string;
}

export interface SchemaTable {
  /** Table name (matches Postgres). May include underscores. */
  table_name: string;
  /** Section number from the markdown ("1", "5.1", "13", …). */
  section_number: string;
  /** Anchor slug derived from the section heading. */
  anchor: string;
  /** Full section body in markdown. */
  body_md: string;
  /** Parsed field definitions (best-effort). */
  fields: SchemaField[];
}

export interface SchemaDocs {
  schema_version: string;
  generated_at: string;
  source_file: string;
  /** Map keyed by table name. */
  tables: Record<string, SchemaTable>;
}

const docs = raw as unknown as SchemaDocs;

export function getSchemaDocs(): SchemaDocs {
  return docs;
}

export function getTableDocs(tableName: string): SchemaTable | undefined {
  return docs.tables[tableName];
}

export function listTableNames(): string[] {
  return Object.keys(docs.tables).sort();
}

export function getFieldDocs(
  tableName: string,
  fieldName: string,
): SchemaField | undefined {
  return docs.tables[tableName]?.fields.find(
    (f) => f.field_name === fieldName,
  );
}
