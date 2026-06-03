export type PropRowType = "string" | "number" | "boolean" | "object" | "array";

export interface PropRow {
  /** Stable identifier so React reconciles rows correctly when the
   * user reorders / removes entries. Never sent to the backend. */
  id: string;
  name: string;
  type: PropRowType;
  /** Raw text from the input; coerced when serialized. */
  defaultText: string;
  /** Comma-separated enum entries. Only meaningful when type==="string". */
  enumText: string;
}

let _rowCounter = 0;

function nextRowId(): string {
  _rowCounter += 1;
  return `row-${_rowCounter}-${Date.now()}`;
}

export function makeEmptyRow(): PropRow {
  return {
    id: nextRowId(),
    name: "",
    type: "string",
    defaultText: "",
    enumText: "",
  };
}

/**
 * Coerce a default-value string into the right primitive given the row
 * type. Returns ``undefined`` when the user left it blank or parsing fails.
 */
function coerceDefault(row: PropRow): unknown {
  const text = row.defaultText.trim();
  if (text === "") return undefined;
  switch (row.type) {
    case "string":
      return text;
    case "number": {
      const n = Number(text);
      return Number.isFinite(n) ? n : undefined;
    }
    case "boolean":
      if (/^(true|yes|1)$/i.test(text)) return true;
      if (/^(false|no|0)$/i.test(text)) return false;
      return undefined;
    case "object":
    case "array":
      try {
        return JSON.parse(text);
      } catch {
        return undefined;
      }
  }
}

/**
 * Serialize rows into the two payloads the backend expects. Rows with
 * a blank name are skipped because they are an empty UI affordance.
 */
export function rowsToPayload(
  rows: PropRow[],
): {
  props_schema: Record<string, unknown>;
  default_props: Record<string, unknown>;
} {
  const props_schema: Record<string, unknown> = {};
  const default_props: Record<string, unknown> = {};
  for (const row of rows) {
    const name = row.name.trim();
    if (!name) continue;
    const entry: Record<string, unknown> = { type: row.type };
    if (row.type === "string" && row.enumText.trim()) {
      const opts: string[] = [];
      for (const option of row.enumText.split(",")) {
        const trimmed = option.trim();
        if (trimmed) opts.push(trimmed);
      }
      if (opts.length > 0) entry.enum = opts;
    }
    const defaultValue = coerceDefault(row);
    if (defaultValue !== undefined) {
      entry.default = defaultValue;
      default_props[name] = defaultValue;
    }
    props_schema[name] = entry;
  }
  return { props_schema, default_props };
}
