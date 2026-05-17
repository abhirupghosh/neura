"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

interface Motion {
  durationMs: number;
  easing: string;
}

function parseDuration(raw: unknown): number {
  if (typeof raw === "number") return raw;
  if (typeof raw === "string") {
    const m = raw.trim().match(/^(\d+(?:\.\d+)?)\s*(ms|s)?$/);
    if (m) {
      const num = Number.parseFloat(m[1]);
      const unit = m[2] ?? "ms";
      return unit === "s" ? num * 1000 : num;
    }
  }
  return 200;
}

function pickMotion(v: Record<string, unknown>): Motion {
  return {
    durationMs: parseDuration(v.duration_ms ?? v.duration),
    easing:
      typeof v.easing === "string"
        ? v.easing
        : "cubic-bezier(0.4, 0, 0.2, 1)",
  };
}

export function TokenCardMotion({ token, onMutate }: Props) {
  const initial = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  const [motion, setMotion] = useState<Motion>(() => pickMotion(initial));
  const [phase, setPhase] = useState(0);
  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setMotion(pickMotion((token.value ?? {}) as Record<string, unknown>));
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  useEffect(() => {
    const id = window.setInterval(
      () => setPhase((p) => (p + 1) % 2),
      Math.max(400, motion.durationMs + 200),
    );
    return () => window.clearInterval(id);
  }, [motion.durationMs]);

  const commit = useCallback(async () => {
    const before = pickMotion(initial);
    if (before.durationMs === motion.durationMs && before.easing === motion.easing) {
      return;
    }
    const next: Record<string, unknown> = {
      ...initial,
      duration_ms: motion.durationMs,
      duration: `${motion.durationMs}ms`,
      easing: motion.easing,
    };
    await save(next);
  }, [motion, initial, save]);

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div
          className="relative h-12 overflow-hidden rounded-md border bg-muted/20"
          data-testid={`token-card-${token.name}-preview`}
        >
          <div
            className="absolute top-1/2 h-3 w-3 -translate-y-1/2 rounded-full bg-foreground"
            style={{
              left: phase === 0 ? "8px" : "calc(100% - 20px)",
              transition: `left ${motion.durationMs}ms ${motion.easing}`,
            }}
          />
        </div>
        {/* Phase 17: stack on phone so duration + easing don't share a
            cramped row; revert to two-up on ``md+``. */}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div className="flex flex-col gap-1">
            <label
              htmlFor={`dur-${token.id}`}
              className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Duration (ms)
            </label>
            <Input
              id={`dur-${token.id}`}
              type="number"
              value={motion.durationMs}
              onChange={(e) =>
                setMotion((m) => ({
                  ...m,
                  durationMs: Number.parseFloat(e.target.value || "0"),
                }))
              }
              onBlur={commit}
              className="h-11 text-base sm:h-7 sm:text-xs"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label
              htmlFor={`ease-${token.id}`}
              className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Easing
            </label>
            <Input
              id={`ease-${token.id}`}
              type="text"
              value={motion.easing}
              onChange={(e) => setMotion((m) => ({ ...m, easing: e.target.value }))}
              onBlur={commit}
              spellCheck={false}
              className="h-11 font-mono text-base sm:h-7 sm:text-xs"
            />
          </div>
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
