"use client";

/**
 * Row-based builder for ``props_schema`` + ``default_props`` on the
 * create-component wizard (Phase 14 / NEURA-525).
 *
 * Each row is one prop name with a discriminated type, an optional
 * default literal, and an optional ``enum`` (comma-separated). The
 * builder emits two payloads:
 *
 *   props_schema = { [name]: { type, enum?, default? } }
 *   default_props = { [name]: default }
 *
 * These shapes line up with how the Inspector's props panel reads them
 * (see ``code-editor/props-panel.tsx``) so a designer who creates a
 * component here can immediately tweak it from the inspector.
 */

import { useCallback } from "react";
import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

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

export interface PropsSchemaBuilderProps {
  rows: PropRow[];
  onChange: (rows: PropRow[]) => void;
}

export const PROP_TYPES: ReadonlyArray<PropRowType> = [
  "string",
  "number",
  "boolean",
  "object",
  "array",
];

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
 * type. Returns ``undefined`` when the user left it blank (so the
 * field is dropped from ``default_props``) or when parsing fails for
 * the object / array cases. Designed to be forgiving — the wizard
 * never blocks submission for a malformed default; the worst case is
 * the field is simply omitted from the payload.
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
 * a blank name are skipped — they're an empty UI affordance, not a
 * declared prop.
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
      const opts = row.enumText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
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

export function PropsSchemaBuilder({ rows, onChange }: PropsSchemaBuilderProps) {
  const updateRow = useCallback(
    (id: string, patch: Partial<PropRow>) => {
      onChange(rows.map((r) => (r.id === id ? { ...r, ...patch } : r)));
    },
    [rows, onChange],
  );

  const removeRow = useCallback(
    (id: string) => {
      onChange(rows.filter((r) => r.id !== id));
    },
    [rows, onChange],
  );

  const addRow = useCallback(() => {
    onChange([...rows, makeEmptyRow()]);
  }, [rows, onChange]);

  return (
    <div className="flex flex-col gap-2" data-testid="props-schema-builder">
      {/* Phase 17 / NEURA-530: hide the column headers on phone — the
          stacked-row layout repeats the label as a placeholder, so a
          separate header row would only consume vertical space. */}
      <div className="hidden grid-cols-[1fr_120px_1fr_1fr_36px] items-center gap-2 px-1 text-[10px] uppercase tracking-wider text-muted-foreground sm:grid">
        <span>Name</span>
        <span>Type</span>
        <span>Default</span>
        <span>Enum (comma-separated)</span>
        <span className="sr-only">Remove</span>
      </div>

      {rows.length === 0 ? (
        <p
          className="rounded-md border border-dashed px-3 py-4 text-center text-xs text-muted-foreground"
          data-testid="props-schema-empty"
        >
          No props declared yet. Add one to expose configuration knobs in
          the Inspector.
        </p>
      ) : null}

      {rows.map((row) => {
        const enumDisabled = row.type !== "string";
        return (
          <div
            key={row.id}
            data-testid="props-schema-row"
            // Phase 17 / NEURA-530: stack to a single column on phone so
            // four inputs + a delete button don't overflow a narrow
            // viewport; restore the 5-column grid on ``sm+``.
            className={cn(
              "flex flex-col gap-2 rounded-md border border-dashed p-2 sm:grid sm:grid-cols-[1fr_120px_1fr_1fr_36px] sm:items-center sm:border-0 sm:p-0",
            )}
          >
            <Input
              value={row.name}
              onChange={(e) => updateRow(row.id, { name: e.target.value })}
              placeholder="label"
              aria-label="Prop name"
              data-testid="props-schema-row-name"
              className="h-11 text-base sm:h-9 sm:text-sm"
            />
            <select
              value={row.type}
              onChange={(e) =>
                updateRow(row.id, { type: e.target.value as PropRowType })
              }
              aria-label="Prop type"
              data-testid="props-schema-row-type"
              className={cn(
                "h-11 cursor-pointer rounded-md border border-input bg-background px-2 text-base",
                "focus:outline-none focus:ring-2 focus:ring-ring",
                "sm:h-9 sm:text-sm",
              )}
            >
              {PROP_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <Input
              value={row.defaultText}
              onChange={(e) =>
                updateRow(row.id, { defaultText: e.target.value })
              }
              placeholder={
                row.type === "boolean"
                  ? "true / false"
                  : row.type === "object"
                    ? "{}"
                    : row.type === "array"
                      ? "[]"
                      : "Click me"
              }
              aria-label="Default value"
              data-testid="props-schema-row-default"
              className="h-11 text-base sm:h-9 sm:text-sm"
            />
            <Input
              value={row.enumText}
              onChange={(e) =>
                updateRow(row.id, { enumText: e.target.value })
              }
              placeholder={enumDisabled ? "—" : "primary, ghost, destructive"}
              aria-label="Enum values"
              disabled={enumDisabled}
              data-testid="props-schema-row-enum"
              className="h-11 text-base sm:h-9 sm:text-sm"
            />
            <Button
              type="button"
              variant="ghost"
              // Phase 17: ``icon-sm`` is 32px — under the 44px tap floor.
              // Bump to ``icon-lg`` (40px) on phone with explicit min-w/h
              // to clear the rule; ``sm+`` reverts to the compact chrome.
              size="icon-sm"
              onClick={() => removeRow(row.id)}
              aria-label="Remove prop"
              data-testid="props-schema-row-remove"
              className="h-11 w-11 self-end sm:h-8 sm:w-8 sm:self-auto"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          </div>
        );
      })}

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={addRow}
        className="self-start"
        data-testid="props-schema-add"
      >
        <Plus className="mr-1.5 h-3.5 w-3.5" />
        Add prop
      </Button>
    </div>
  );
}
