/**
 * Structured props editor for the Inspector Code tab (Phase 7).
 *
 * Reads ``props_schema`` / ``default_props`` off a Component row and
 * renders an inferred control per prop:
 *
 *   - ``type: 'string'``         → ``<input type="text">`` (or ``<select>``
 *                                  when ``enum`` is present).
 *   - ``type: 'number' | 'integer'`` → ``<input type="number">``.
 *   - ``type: 'boolean'``        → checkbox.
 *   - ``type: 'color'`` OR name matches /color|background|bg|fill|.../i →
 *     token color picker (live tokens via ``useTokensByFamily``).
 *   - ``type: 'array' | 'object'`` (or anything unknown) → JSON textarea
 *     so the user can still set the value, just with no syntactic help.
 *
 * The shape of ``props_schema`` in production seed data is unknown — the
 * SQL column is ``jsonb`` with no enforced sub-schema. We treat each
 * entry as ``{type?, enum?, description?}`` and fall back to a JSON
 * textarea for anything we can't interpret. This is the same posture the
 * tokens/sequences UIs take.
 */
"use client";

import { useCallback, useMemo, useState } from "react";
import { Copy, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import { TokenColorPicker } from "./token-color-picker";

type PropType = "string" | "number" | "integer" | "boolean" | "color" | "array" | "object" | "unknown";

interface PropSchema {
  type?: string;
  enum?: unknown[];
  description?: string;
  // Anything else the seed might attach (``items``, ``properties``, …) is
  // ignored — JSON-textarea fallback covers it.
  [extra: string]: unknown;
}

interface PropsPanelProps {
  /** Top-level keys are prop names; values are best-effort JSON-schema-ish. */
  propsSchema: Record<string, unknown> | null | undefined;
  defaultProps?: Record<string, unknown> | null;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  /** Component display name — used in the Copy-as-JSX output. */
  componentName?: string;
}

const COLOR_NAME_PATTERN = /color|background|bg|fill|stroke|border/i;

function isPropSchema(v: unknown): v is PropSchema {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function inferType(name: string, schema: PropSchema | undefined): PropType {
  const declared = schema?.type;
  if (declared === "string") {
    return COLOR_NAME_PATTERN.test(name) ? "color" : "string";
  }
  if (declared === "number") return "number";
  if (declared === "integer") return "integer";
  if (declared === "boolean") return "boolean";
  if (declared === "color") return "color";
  if (declared === "array") return "array";
  if (declared === "object") return "object";
  if (!declared && COLOR_NAME_PATTERN.test(name)) return "color";
  return "unknown";
}

function toJsxValueLiteral(v: unknown): string {
  if (v === undefined || v === null) return "null";
  if (typeof v === "string") {
    return JSON.stringify(v);
  }
  if (typeof v === "boolean" || typeof v === "number") return String(v);
  try {
    return JSON.stringify(v);
  } catch {
    return "null";
  }
}

function emitJsx(
  componentName: string,
  values: Record<string, unknown>,
): string {
  const safeName = componentName.replace(/[^A-Za-z0-9_]/g, "") || "Component";
  const keys = Object.keys(values);
  if (keys.length === 0) return `<${safeName} />`;
  const lines = keys.map((key) => {
    const v = values[key];
    if (v === true) return `  ${key}`;
    if (typeof v === "string") return `  ${key}=${JSON.stringify(v)}`;
    if (v === false) return `  ${key}={false}`;
    return `  ${key}={${toJsxValueLiteral(v)}}`;
  });
  return `<${safeName}\n${lines.join("\n")}\n/>`;
}

interface SinglePropEditorProps {
  name: string;
  schema: PropSchema | undefined;
  value: unknown;
  defaultValue: unknown;
  onChange: (next: unknown) => void;
  onReset: () => void;
}

function SinglePropEditor({
  name,
  schema,
  value,
  defaultValue,
  onChange,
  onReset,
}: SinglePropEditorProps) {
  const propType = inferType(name, schema);
  const enumValues = Array.isArray(schema?.enum) ? (schema!.enum as unknown[]) : null;

  let control: React.ReactNode = null;
  if (enumValues && enumValues.length > 0) {
    control = (
      <select
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(e) => onChange(e.target.value)}
        className="h-7 w-full rounded-md border border-input bg-background px-1.5 text-xs"
        data-testid={`prop-${name}-select`}
      >
        <option value="">—</option>
        {enumValues.map((opt) => (
          <option key={String(opt)} value={String(opt)}>
            {String(opt)}
          </option>
        ))}
      </select>
    );
  } else if (propType === "boolean") {
    control = (
      <label className="flex items-center gap-2 text-xs">
        <input
          type="checkbox"
          checked={Boolean(value)}
          onChange={(e) => onChange(e.target.checked)}
          data-testid={`prop-${name}-checkbox`}
        />
        <span className="font-mono text-muted-foreground">
          {Boolean(value) ? "true" : "false"}
        </span>
      </label>
    );
  } else if (propType === "number" || propType === "integer") {
    control = (
      <input
        type="number"
        value={value === undefined || value === null ? "" : Number(value)}
        onChange={(e) =>
          onChange(e.target.value === "" ? null : Number(e.target.value))
        }
        step={propType === "integer" ? 1 : "any"}
        className="h-7 w-full rounded-md border border-input bg-background px-1.5 text-xs"
        data-testid={`prop-${name}-number`}
      />
    );
  } else if (propType === "color") {
    control = (
      <TokenColorPicker
        value={typeof value === "string" ? value : ""}
        onChange={(v) => onChange(v)}
      />
    );
  } else if (propType === "string") {
    control = (
      <input
        type="text"
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(e) => onChange(e.target.value)}
        className="h-7 w-full rounded-md border border-input bg-background px-1.5 text-xs font-mono"
        data-testid={`prop-${name}-text`}
      />
    );
  } else {
    // array / object / unknown — JSON textarea fallback.
    let serialized = "";
    try {
      serialized =
        value === undefined ? "" : JSON.stringify(value, null, 2);
    } catch {
      serialized = "";
    }
    control = (
      <Textarea
        value={serialized}
        onChange={(e) => {
          const text = e.target.value;
          if (text.trim() === "") {
            onChange(undefined);
            return;
          }
          try {
            onChange(JSON.parse(text));
          } catch {
            // Keep raw text on the field but don't propagate invalid JSON
            // until the user fixes it — store as string so the form keeps
            // showing what they typed.
            onChange(text);
          }
        }}
        className="min-h-[60px] w-full font-mono text-[11px]"
        data-testid={`prop-${name}-json`}
      />
    );
  }

  return (
    <div
      className="flex flex-col gap-1"
      data-testid={`prop-${name}`}
      data-prop-type={propType}
    >
      <div className="flex items-center justify-between">
        <label className="text-[11px] font-medium text-foreground">
          {name}
          {schema?.description ? (
            <span className="ml-1 text-muted-foreground">
              — {String(schema.description)}
            </span>
          ) : null}
        </label>
        {defaultValue !== undefined ? (
          <button
            type="button"
            onClick={onReset}
            className="text-[10px] text-muted-foreground hover:text-foreground"
            title={`Reset to default: ${JSON.stringify(defaultValue)}`}
            data-testid={`prop-${name}-reset`}
          >
            <RotateCcw className="inline-block h-3 w-3" />
          </button>
        ) : null}
      </div>
      {control}
    </div>
  );
}

export function PropsPanel({
  propsSchema,
  defaultProps,
  value,
  onChange,
  componentName = "Component",
}: PropsPanelProps) {
  const [copied, setCopied] = useState(false);

  const entries = useMemo(() => {
    const schemaEntries: [string, PropSchema | undefined][] = [];
    if (propsSchema) {
      for (const [k, v] of Object.entries(propsSchema)) {
        schemaEntries.push([k, isPropSchema(v) ? (v as PropSchema) : undefined]);
      }
    }
    return schemaEntries;
  }, [propsSchema]);

  const setKey = useCallback(
    (key: string, next: unknown) => {
      const merged = { ...value, [key]: next };
      if (next === undefined) delete merged[key];
      onChange(merged);
    },
    [onChange, value],
  );

  const handleCopy = useCallback(async () => {
    const text = emitJsx(componentName, value);
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard API blocked — surface text inline so the user can copy
      // by hand.
      setCopied(false);
    }
  }, [componentName, value]);

  if (!propsSchema || entries.length === 0) {
    return (
      <div
        className="rounded-md border border-dashed bg-muted/30 p-3 text-xs text-muted-foreground"
        data-testid="props-panel-empty"
      >
        This component has no <code className="font-mono">props_schema</code>{" "}
        recorded yet. Add one in the Prose tab to power the live props editor.
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-3 rounded-md border bg-background p-3"
      data-testid="props-panel"
    >
      <div className="flex items-center justify-between">
        <h4 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Props
        </h4>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => void handleCopy()}
          data-testid="props-panel-copy-jsx"
        >
          <Copy className="mr-1 h-3 w-3" />
          {copied ? "Copied" : "Copy as JSX"}
        </Button>
      </div>

      <div className={cn("flex flex-col gap-3")}>
        {entries.map(([name, schema]) => (
          <SinglePropEditor
            key={name}
            name={name}
            schema={schema}
            value={value[name]}
            defaultValue={defaultProps?.[name]}
            onChange={(next) => setKey(name, next)}
            onReset={() => setKey(name, defaultProps?.[name])}
          />
        ))}
      </div>
    </div>
  );
}
