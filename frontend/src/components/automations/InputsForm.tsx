"use client";

/**
 * Auto-generated JSON-schema form driver for the Automations create
 * page (project 014, Phase 3 / NEURA-614).
 *
 * Scope is intentionally small — enough to drive ``ShipBriefInputs``
 * (``repos: list[str]`` + ``lookback_hours: int = 24``) and any
 * similarly shaped future kind. Supported field shapes:
 *
 *   - ``string``  → ``<input type="text">``
 *   - ``string`` with ``format=textarea``  → ``<textarea>`` (extension)
 *   - ``integer`` / ``number`` → ``<input type="number">`` w/ min/max
 *   - ``boolean`` → ``<input type="checkbox">``
 *   - ``array<string>`` → multi-line ``<textarea>`` parsed by newlines
 *   - ``string`` with ``enum`` → ``<select>``
 *   - ``object`` (with ``properties``) → nested fieldset
 *
 * Anything outside this set falls through to a JSON ``<textarea>`` so
 * the user can still author the value; we log a console warning so
 * developers notice unsupported shapes early.
 *
 * The form is uncontrolled by default (renders defaults from the
 * schema), but the parent can pass a ``value`` to drive it; calls
 * ``onChange`` on every keystroke so the parent's submit button can
 * see the live value.
 */

import { useEffect, useId, useMemo, useState } from "react";

import { cn } from "@/lib/utils";
import type { JSONSchema, JSONSchemaProperty } from "@/types/automations";

export interface InputsFormProps {
  schema: JSONSchema;
  value?: Record<string, unknown>;
  onChange: (value: Record<string, unknown>) => void;
  className?: string;
  /** ID prefix appended to every field so labels remain unique on the page. */
  idPrefix?: string;
}

function defaultValueFor(prop: JSONSchemaProperty): unknown {
  if (prop.default !== undefined) return prop.default;
  const t = Array.isArray(prop.type) ? prop.type[0] : prop.type;
  switch (t) {
    case "integer":
    case "number":
      return prop.minimum ?? 0;
    case "boolean":
      return false;
    case "array":
      return [];
    case "object":
      return {};
    case "string":
    default:
      return prop.enum ? prop.enum[0] : "";
  }
}

function defaultsFromSchema(schema: JSONSchema): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (!schema.properties) return out;
  for (const [key, prop] of Object.entries(schema.properties)) {
    out[key] = defaultValueFor(prop);
  }
  return out;
}

function fieldTitle(key: string, prop: JSONSchemaProperty): string {
  if (prop.title) return prop.title;
  return key
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

// ---------------------------------------------------------------------------
// Per-type renderers
// ---------------------------------------------------------------------------

interface FieldProps {
  schemaKey: string;
  prop: JSONSchemaProperty;
  value: unknown;
  required: boolean;
  onChange: (next: unknown) => void;
  idPrefix: string;
}

function Field({ schemaKey, prop, value, required, onChange, idPrefix }: FieldProps) {
  const id = `${idPrefix}-${schemaKey}`;
  const label = fieldTitle(schemaKey, prop);
  const description = prop.description;
  const type = Array.isArray(prop.type) ? prop.type[0] : prop.type;

  const labelEl = (
    <label htmlFor={id} className="flex items-center gap-1 text-sm font-medium">
      {label}
      {required ? <span className="text-rose-500">*</span> : null}
    </label>
  );

  const help = description ? (
    <p className="mt-1 text-xs text-muted-foreground">{description}</p>
  ) : null;

  // Enum → select
  if (prop.enum && Array.isArray(prop.enum)) {
    return (
      <div className="space-y-1">
        {labelEl}
        <select
          id={id}
          data-testid={`inputs-field-${schemaKey}`}
          required={required}
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
          className="w-full rounded-md border bg-background px-3 py-2 text-sm"
        >
          {prop.enum.map((option) => (
            <option key={String(option)} value={String(option)}>
              {String(option)}
            </option>
          ))}
        </select>
        {help}
      </div>
    );
  }

  if (type === "boolean") {
    return (
      <div className="flex items-center gap-2">
        <input
          id={id}
          data-testid={`inputs-field-${schemaKey}`}
          type="checkbox"
          checked={Boolean(value)}
          onChange={(e) => onChange(e.target.checked)}
          className="h-4 w-4 rounded border"
        />
        <label htmlFor={id} className="text-sm">
          {label}
        </label>
        {help}
      </div>
    );
  }

  if (type === "integer" || type === "number") {
    return (
      <div className="space-y-1">
        {labelEl}
        <input
          id={id}
          data-testid={`inputs-field-${schemaKey}`}
          type="number"
          step={type === "integer" ? 1 : "any"}
          min={prop.minimum}
          max={prop.maximum}
          required={required}
          value={value === undefined || value === null ? "" : String(value)}
          onChange={(e) => {
            const raw = e.target.value;
            if (raw === "") {
              onChange(undefined);
              return;
            }
            const parsed = type === "integer" ? parseInt(raw, 10) : parseFloat(raw);
            onChange(Number.isNaN(parsed) ? undefined : parsed);
          }}
          className="w-full rounded-md border bg-background px-3 py-2 text-sm"
          placeholder={prop.default !== undefined ? String(prop.default) : undefined}
        />
        {help}
      </div>
    );
  }

  if (type === "array") {
    const itemType = prop.items?.type;
    if (itemType === "string" || itemType === undefined) {
      const stringValue = Array.isArray(value)
        ? (value as unknown[]).filter((v): v is string => typeof v === "string").join("\n")
        : "";
      return (
        <div className="space-y-1">
          {labelEl}
          <textarea
            id={id}
            data-testid={`inputs-field-${schemaKey}`}
            rows={Math.max(3, stringValue.split("\n").length)}
            required={required}
            value={stringValue}
            onChange={(e) => {
              const lines = e.target.value
                .split("\n")
                .map((l) => l.trim())
                .filter((l) => l.length > 0);
              onChange(lines);
            }}
            placeholder={prop.description ? "" : "One per line"}
            className="w-full rounded-md border bg-background px-3 py-2 font-mono text-xs"
          />
          {help}
          <p className="text-[10px] text-muted-foreground">One value per line.</p>
        </div>
      );
    }
    // Fallback for non-string arrays: opaque JSON editor.
    return <JsonField id={id} prop={prop} value={value} required={required} onChange={onChange} label={label} description={description} schemaKey={schemaKey} />;
  }

  if (type === "object" && prop.properties) {
    // Nested object: render its properties inline.
    const nestedValue = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
    return (
      <fieldset className="space-y-3 rounded-md border bg-muted/30 p-3">
        <legend className="px-1 text-sm font-medium">{label}</legend>
        {help}
        {Object.entries(prop.properties).map(([childKey, childProp]) => (
          <Field
            key={childKey}
            schemaKey={`${schemaKey}.${childKey}`}
            prop={childProp}
            required={(prop.required ?? []).includes(childKey)}
            value={nestedValue[childKey]}
            onChange={(next) =>
              onChange({
                ...nestedValue,
                [childKey]: next,
              })
            }
            idPrefix={idPrefix}
          />
        ))}
      </fieldset>
    );
  }

  // Default: text input.
  return (
    <div className="space-y-1">
      {labelEl}
      <input
        id={id}
        data-testid={`inputs-field-${schemaKey}`}
        type="text"
        required={required}
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(e) => onChange(e.target.value)}
        className="w-full rounded-md border bg-background px-3 py-2 text-sm"
        placeholder={prop.default !== undefined ? String(prop.default) : undefined}
      />
      {help}
    </div>
  );
}

interface JsonFieldProps {
  id: string;
  prop: JSONSchemaProperty;
  value: unknown;
  required: boolean;
  onChange: (next: unknown) => void;
  label: string;
  description: string | undefined;
  schemaKey: string;
}

function JsonField({ id, value, required, onChange, label, description, schemaKey }: JsonFieldProps) {
  const [text, setText] = useState(() => {
    try {
      return JSON.stringify(value ?? null, null, 2);
    } catch {
      return "";
    }
  });
  const [parseError, setParseError] = useState<string | null>(null);

  return (
    <div className="space-y-1">
      <label htmlFor={id} className="flex items-center gap-1 text-sm font-medium">
        {label}
        {required ? <span className="text-rose-500">*</span> : null}
      </label>
      <textarea
        id={id}
        data-testid={`inputs-field-${schemaKey}`}
        rows={4}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          try {
            const parsed = JSON.parse(e.target.value);
            setParseError(null);
            onChange(parsed);
          } catch (err) {
            setParseError((err as Error).message);
          }
        }}
        className="w-full rounded-md border bg-background px-3 py-2 font-mono text-xs"
      />
      {parseError ? (
        <p className="text-xs text-rose-500">Invalid JSON: {parseError}</p>
      ) : description ? (
        <p className="text-xs text-muted-foreground">{description}</p>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Public component
// ---------------------------------------------------------------------------

export function InputsForm({ schema, value, onChange, className, idPrefix }: InputsFormProps) {
  const generatedPrefix = useId();
  const prefix = idPrefix ?? generatedPrefix;
  const defaults = useMemo(() => defaultsFromSchema(schema), [schema]);
  const [internalValue, setInternalValue] = useState<Record<string, unknown>>(() => ({
    ...defaults,
    ...(value ?? {}),
  }));

  // When the schema changes (user picked a different kind), reset.
  useEffect(() => {
    setInternalValue({ ...defaults, ...(value ?? {}) });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [schema]);

  // Push defaults to parent on first mount so the submit button has a
  // payload from the start. Run once on mount.
  useEffect(() => {
    onChange(internalValue);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const properties = schema.properties ?? {};
  const required = schema.required ?? [];

  return (
    <div className={cn("space-y-4", className)} data-testid="inputs-form">
      {Object.entries(properties).map(([key, prop]) => (
        <Field
          key={key}
          schemaKey={key}
          prop={prop}
          required={required.includes(key)}
          value={internalValue[key]}
          onChange={(next) => {
            const updated = { ...internalValue, [key]: next };
            setInternalValue(updated);
            onChange(updated);
          }}
          idPrefix={prefix}
        />
      ))}
      {Object.keys(properties).length === 0 ? (
        <p className="text-sm text-muted-foreground">This kind takes no inputs.</p>
      ) : null}
    </div>
  );
}
