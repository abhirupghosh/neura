"use client";

import { useCallback, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

interface Shadow {
  x: number;
  y: number;
  blur: number;
  spread: number;
  color: string;
}

function pickShadow(v: Record<string, unknown>): Shadow {
  return {
    x: typeof v.offsetX === "number" ? v.offsetX : typeof v.x === "number" ? v.x : 0,
    y: typeof v.offsetY === "number" ? v.offsetY : typeof v.y === "number" ? v.y : 4,
    blur: typeof v.blur === "number" ? v.blur : 12,
    spread: typeof v.spread === "number" ? v.spread : -2,
    color: typeof v.color === "string" ? v.color : "#0f172a26",
  };
}

function toCss(s: Shadow): string {
  return `${s.x}px ${s.y}px ${s.blur}px ${s.spread}px ${s.color}`;
}

export function TokenCardShadow({ token, onMutate }: Props) {
  const initial = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  // Multi-layer arrays are read-only — show first layer for editing.
  const isArray = Array.isArray(initial);
  const seed = isArray
    ? pickShadow((initial as unknown as Record<string, unknown>[])[0] ?? {})
    : pickShadow(initial);
  const [shadow, setShadow] = useState<Shadow>(seed);
  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    const v = (token.value ?? {}) as Record<string, unknown>;
    const next = Array.isArray(v)
      ? pickShadow((v as unknown as Record<string, unknown>[])[0] ?? {})
      : pickShadow(v);
    setShadow(next);
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const commit = useCallback(async () => {
    const before = isArray
      ? pickShadow((initial as unknown as Record<string, unknown>[])[0] ?? {})
      : pickShadow(initial);
    if (
      before.x === shadow.x &&
      before.y === shadow.y &&
      before.blur === shadow.blur &&
      before.spread === shadow.spread &&
      before.color === shadow.color
    ) {
      return;
    }
    const next: Record<string, unknown> = isArray
      ? // Preserve multi-layer arrays: replace only layer 0.
        ({
          ...initial,
        } as Record<string, unknown>)
      : ({ ...initial, ...shadow, offsetX: shadow.x, offsetY: shadow.y } as Record<string, unknown>);
    if (!isArray) {
      next.x = shadow.x;
      next.y = shadow.y;
      next.blur = shadow.blur;
      next.spread = shadow.spread;
      next.color = shadow.color;
    }
    await save(next);
  }, [shadow, initial, isArray, save]);

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div className="rounded-md border bg-muted/20 p-4">
          <div
            className="h-16 rounded-md bg-card"
            style={{ boxShadow: toCss(shadow) }}
            data-testid={`token-card-${token.name}-preview`}
          />
        </div>
        {/* Phase 17 / NEURA-530: stack to one column at <md, two on md+
            so the offset/blur/spread fields wrap rather than overflow. */}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {(["x", "y", "blur", "spread"] as const).map((field) => (
            <div key={field} className="flex flex-col gap-1">
              <label
                htmlFor={`${field}-${token.id}`}
                className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
              >
                {field}
              </label>
              <Input
                id={`${field}-${token.id}`}
                type="number"
                value={shadow[field]}
                onChange={(e) =>
                  setShadow((s) => ({ ...s, [field]: Number.parseFloat(e.target.value || "0") }))
                }
                onBlur={commit}
                className="h-11 text-base sm:h-7 sm:text-xs"
              />
            </div>
          ))}
        </div>
        <div className="flex flex-col gap-1">
          <label
            htmlFor={`color-${token.id}`}
            className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
          >
            Color
          </label>
          <Input
            id={`color-${token.id}`}
            type="text"
            value={shadow.color}
            onChange={(e) => setShadow((s) => ({ ...s, color: e.target.value }))}
            onBlur={commit}
            spellCheck={false}
            className="h-11 font-mono text-base sm:h-7 sm:text-xs"
          />
        </div>
        {saving ? (
          <span className="text-[10px] text-muted-foreground">Saving…</span>
        ) : null}
        {writeError ? (
          <div
            role="alert"
            className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1 text-[11px] text-rose-600"
          >
            {writeError}
          </div>
        ) : null}
        {isArray ? (
          <p className="text-[10px] text-muted-foreground">
            This token stores a multi-layer shadow stack. Inline editing
            mutates layer 0 only.
          </p>
        ) : null}
      </div>
    </TokenCardShell>
  );
}
