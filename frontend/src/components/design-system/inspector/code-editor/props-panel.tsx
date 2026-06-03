/**
 * Structured props editor for the Inspector Code tab (Phase 7 → extended in Phase 13).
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
 *   - ``type: 'spacing'`` OR name matches /spacing|gap|margin|padding|inset|offset/i →
 *     token spacing picker.
 *   - ``type: 'radius'`` OR name matches /radius|round|corner/i →
 *     token radius picker.
 *   - ``type: 'shadow'`` OR name matches /shadow|elevation/i →
 *     token shadow picker.
 *   - ``type: 'motion'`` OR name matches /duration|motion|transition|timing|easing/i →
 *     token motion picker.
 *   - ``type: 'typography'`` OR name matches /font|typography|text-?style|.../i →
 *     token typography picker.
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
import type { DragEvent } from "react";
import { Copy, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useInspectorToast } from "@/components/design-system/inspector/toast";
import {
  dragHasTokenPayload,
  parseTokenDragPayload,
} from "@/components/design-system/inspector/token-chip-dnd";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import {
  componentTokenBindingsKey,
  upsertComponentTokenBinding,
} from "@/lib/design-system/tokens";
import { cn } from "@/lib/utils";
import { useSWRConfig } from "swr";
import { TokenColorPicker } from "./token-color-picker";
import { TokenMotionPicker } from "./token-motion-picker";
import { TokenRadiusPicker } from "./token-radius-picker";
import { TokenShadowPicker } from "./token-shadow-picker";
import { TokenSpacingPicker } from "./token-spacing-picker";
import { TokenTypographyPicker } from "./token-typography-picker";

type PropType =
  | "string"
  | "number"
  | "integer"
  | "boolean"
  | "color"
  | "typography"
  | "spacing"
  | "radius"
  | "shadow"
  | "motion"
  | "array"
  | "object"
  | "unknown";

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
  /**
   * Component slug — when provided, each prop row becomes a drop
   * target for ``<TokenChip draggable>`` payloads and a successful drop
   * persists the binding via ``PUT /components/{slug}/tokens/{prop_name}``.
   * Omit this in contexts (preview, embedded editor) where token
   * binding doesn't apply.
   */
  componentSlug?: string;
}

// Color is matched first; the other families are mutually exclusive so
// the picker only ever has one obvious "best" inference per prop name.
// We deliberately keep the regexes loose (single-word fragments)
// because real-world props_schema entries name things like ``paddingX``
// / ``cornerRadius`` / ``transitionDuration`` and the picker is more
// useful when it errs toward fewer raw JSON textareas.
const COLOR_NAME_PATTERN = /color|background|bg|fill|stroke|border/i;
const SPACING_NAME_PATTERN = /spacing|gap|margin|padding|inset|offset/i;
const RADIUS_NAME_PATTERN = /radius|round|corner/i;
const SHADOW_NAME_PATTERN = /shadow|elevation/i;
const MOTION_NAME_PATTERN = /duration|motion|transition|timing|easing/i;
const TYPOGRAPHY_NAME_PATTERN =
  /font|typography|text-?style|text-?variant|textstyle|textvariant/i;

function isPropSchema(v: unknown): v is PropSchema {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function inferTokenFamilyFromName(name: string): PropType | null {
  if (COLOR_NAME_PATTERN.test(name)) return "color";
  if (SPACING_NAME_PATTERN.test(name)) return "spacing";
  if (RADIUS_NAME_PATTERN.test(name)) return "radius";
  if (SHADOW_NAME_PATTERN.test(name)) return "shadow";
  if (MOTION_NAME_PATTERN.test(name)) return "motion";
  if (TYPOGRAPHY_NAME_PATTERN.test(name)) return "typography";
  return null;
}

function inferType(name: string, schema: PropSchema | undefined): PropType {
  const declared = schema?.type;
  // Explicit ``type`` always wins — designers can override the heuristic
  // by stamping ``{type: "color"}`` on the schema entry.
  if (
    declared === "color" ||
    declared === "typography" ||
    declared === "spacing" ||
    declared === "radius" ||
    declared === "shadow" ||
    declared === "motion"
  ) {
    return declared;
  }
  if (declared === "string") {
    const inferred = inferTokenFamilyFromName(name);
    return inferred ?? "string";
  }
  if (declared === "number" || declared === "integer") {
    // Spacing / radius / motion are common as raw numbers in seed data
    // (e.g. ``paddingX: 12``) — promote them to the picker so the user
    // can swap in a token, but fall back to the number input.
    const inferred = inferTokenFamilyFromName(name);
    if (
      inferred === "spacing" ||
      inferred === "radius" ||
      inferred === "motion"
    ) {
      return inferred;
    }
    return declared === "integer" ? "integer" : "number";
  }
  if (declared === "boolean") return "boolean";
  if (declared === "array") return "array";
  if (declared === "object") return "object";
  if (!declared) {
    const inferred = inferTokenFamilyFromName(name);
    if (inferred) return inferred;
  }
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
  /**
   * Drop wiring — when ``onTokenDrop`` is provided the row exposes
   * drag/drop handlers and shows a "drop a token here" hint while a
   * compatible payload is being dragged over the page.
   */
  onTokenDrop?: (payload: { tokenId: string; family: string; name: string }) => void;
}

function SinglePropEditor({
  name,
  schema,
  value,
  defaultValue,
  onChange,
  onReset,
  onTokenDrop,
}: SinglePropEditorProps) {
  const [isDropTarget, setIsDropTarget] = useState(false);

  const handleDragOver = (ev: DragEvent<HTMLDivElement>) => {
    if (!onTokenDrop) return;
    if (!dragHasTokenPayload(ev.dataTransfer)) return;
    // ``dropEffect`` must be set during dragover for the drop to fire.
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "copy";
  };

  const handleDragEnter = (ev: DragEvent<HTMLDivElement>) => {
    if (!onTokenDrop) return;
    // Some browsers (Firefox) only expose ``types`` from dragenter
    // onwards — we cannot peek at the payload yet, but the types list
    // tells us whether the source declared our custom MIME.
    if (!dragHasTokenPayload(ev.dataTransfer)) return;
    ev.preventDefault();
    setIsDropTarget(true);
  };

  const handleDragLeave = () => {
    if (!onTokenDrop) return;
    setIsDropTarget(false);
  };

  const handleDrop = (ev: DragEvent<HTMLDivElement>) => {
    if (!onTokenDrop) return;
    const payload = parseTokenDragPayload(ev.dataTransfer);
    setIsDropTarget(false);
    if (!payload) return;
    ev.preventDefault();
    onTokenDrop(payload);
  };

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
        <option value="">(none)</option>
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
        aria-label={`${name} property value`}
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
  } else if (propType === "typography") {
    control = (
      <TokenTypographyPicker
        value={value}
        onChange={(v) => onChange(v)}
      />
    );
  } else if (propType === "spacing") {
    control = (
      <TokenSpacingPicker value={value} onChange={(v) => onChange(v)} />
    );
  } else if (propType === "radius") {
    control = (
      <TokenRadiusPicker value={value} onChange={(v) => onChange(v)} />
    );
  } else if (propType === "shadow") {
    control = (
      <TokenShadowPicker value={value} onChange={(v) => onChange(v)} />
    );
  } else if (propType === "motion") {
    control = (
      <TokenMotionPicker value={value} onChange={(v) => onChange(v)} />
    );
  } else if (propType === "string") {
    control = (
      <input
        type="text"
        aria-label={`${name} property value`}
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
      className={cn(
        "flex flex-col gap-1 rounded-md transition-shadow",
        // Tiny inset padding so the ring has somewhere to sit without
        // shifting the layout. Drop target gets a strong primary ring
        // + tint so designers see the affordance during a drag.
        onTokenDrop && "-mx-1 px-1",
        isDropTarget &&
          "bg-primary/5 ring-2 ring-primary ring-offset-1 ring-offset-background",
      )}
      data-testid={`prop-${name}`}
      data-prop-type={propType}
      data-drop-target={onTokenDrop ? "true" : undefined}
      data-drop-active={isDropTarget ? "true" : undefined}
      onDragOver={onTokenDrop ? handleDragOver : undefined}
      onDragEnter={onTokenDrop ? handleDragEnter : undefined}
      onDragLeave={onTokenDrop ? handleDragLeave : undefined}
      onDrop={onTokenDrop ? handleDrop : undefined}
    >
      <div className="flex items-center justify-between">
        <label className="text-[11px] font-medium text-foreground">
          {name}
          {schema?.description ? (
            <span className="ml-1 text-muted-foreground">
              : {String(schema.description)}
            </span>
          ) : null}
        </label>
        <div className="flex items-center gap-1.5">
          {isDropTarget ? (
            <span
              className="text-[10px] font-medium text-primary"
              data-testid={`prop-${name}-drop-hint`}
            >
              drop to bind
            </span>
          ) : null}
          {defaultValue !== undefined ? (
            <button
              type="button"
              onClick={onReset}
              className="text-[10px] text-muted-foreground hover:text-foreground"
              title={`Reset to default: ${JSON.stringify(defaultValue)}`}
              data-testid={`prop-${name}-reset`}
            >
              <RotateCcw className="inline-block size-3" />
            </button>
          ) : null}
        </div>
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
  componentSlug,
}: PropsPanelProps) {
  const [copied, setCopied] = useState(false);
  const { mutate } = useSWRConfig();
  const { showToast } = useInspectorToast();

  const handleTokenDrop = useCallback(
    async (
      propName: string,
      payload: { tokenId: string; family: string; name: string },
    ) => {
      if (!componentSlug) return;
      const bindingsKey = componentTokenBindingsKey(componentSlug);
      try {
        await upsertComponentTokenBinding(
          componentSlug,
          propName,
          payload.tokenId,
        );
        // Revalidate the bindings cache so the Tokens tab updates.
        if (bindingsKey) await mutate(bindingsKey);
        showToast(
          `Bound ${propName} → ${payload.family} · ${payload.name}`,
          "success",
        );
      } catch (err) {
        if (err instanceof DesignSystemFetchError) {
          if (err.status === 401 || err.status === 403) {
            showToast(
              "Sign in to bind tokens, read-only mode active",
              "warning",
            );
          } else if (err.status === 404) {
            showToast("Token not found", "warning");
          } else {
            const detail = err.detail as { detail?: unknown } | null;
            const reason =
              detail && typeof detail.detail === "string"
                ? detail.detail
                : err.message;
            showToast(reason, "warning");
          }
        } else {
          showToast(
            err instanceof Error ? err.message : "Binding failed",
            "warning",
          );
        }
        if (bindingsKey) await mutate(bindingsKey);
      }
    },
    [componentSlug, mutate, showToast],
  );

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
          <Copy className="mr-1 size-3" />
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
            onTokenDrop={
              componentSlug
                ? (payload) => void handleTokenDrop(name, payload)
                : undefined
            }
          />
        ))}
      </div>
    </div>
  );
}
