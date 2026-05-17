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
    const num = Number.parseInt(v.value, 10);
    if (Number.isFinite(num)) return num;
  }
  return 0;
}

export function TokenCardZIndex({ token, onMutate }: Props) {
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

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div className="relative h-12 overflow-hidden rounded-md border bg-muted/20">
          <div className="absolute bottom-1 left-3 h-6 w-12 rounded-sm border border-foreground/30 bg-card" />
          <div className="absolute bottom-3 left-7 h-6 w-12 rounded-sm border border-foreground/40 bg-card/80" />
          <div className="absolute bottom-5 left-11 h-6 w-12 rounded-sm border border-foreground bg-foreground/90 shadow-md" />
        </div>
        <div className="flex flex-col gap-1">
          <label
            htmlFor={`z-${token.id}`}
            className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
          >
            z-index
          </label>
          <Input
            id={`z-${token.id}`}
            type="number"
            value={value}
            onChange={(e) => setValue(Number.parseInt(e.target.value || "0", 10))}
            onBlur={commit}
            className="h-11 text-base sm:h-7 sm:text-xs"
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
