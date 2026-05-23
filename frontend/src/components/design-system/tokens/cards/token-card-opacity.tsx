"use client";

import { useCallback, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

function pickValue(v: Record<string, unknown>): number {
  if (typeof v.value === "number") return v.value;
  if (typeof v.value === "string") {
    const num = Number.parseFloat(v.value);
    if (Number.isFinite(num)) return num;
  }
  return 1;
}

export function TokenCardOpacity({ token, onMutate }: Props) {
  const initial = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  const [value, setValue] = useState<number>(() => pickValue(initial));
  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setValue(pickValue((token.value ?? {}) as Record<string, unknown>));
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const commit = useCallback(async () => {
    const before = pickValue(initial);
    if (before === value) return;
    await save({ ...initial, value });
  }, [value, initial, save]);

  const clamped = Math.max(0, Math.min(1, value));

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div className="relative h-12 overflow-hidden rounded-md border bg-[linear-gradient(45deg,#f1f1f1_25%,transparent_25%,transparent_75%,#f1f1f1_75%),linear-gradient(45deg,#f1f1f1_25%,transparent_25%,transparent_75%,#f1f1f1_75%)] bg-[length:12px_12px] bg-[position:0_0,6px_6px]">
          <div
            className="h-full w-full bg-foreground"
            style={{ opacity: clamped }}
            data-testid={`token-card-${token.name}-preview`}
          />
        </div>
        <div className="flex items-center gap-3">
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={clamped}
            onChange={(e) => setValue(Number.parseFloat(e.target.value))}
            onMouseUp={commit}
            onTouchEnd={commit}
            onKeyUp={commit}
            // Phase 17: ``min-h-11`` gives the native range a 44px hit
            // strip on phone so the thumb is easy to grab; ``md+``
            // reverts to the browser default.
            className="min-h-11 flex-1 sm:min-h-0"
            aria-label="Opacity slider"
            data-testid={`token-card-${token.name}-slider`}
          />
          <Input
            type="number"
            min={0}
            max={1}
            step={0.05}
            value={value}
            onChange={(e) => setValue(Number.parseFloat(e.target.value || "0"))}
            onBlur={commit}
            className="h-11 w-20 text-base sm:h-7 sm:text-xs"
            data-testid={`token-card-${token.name}-input`}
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
      </div>
    </TokenCardShell>
  );
}
