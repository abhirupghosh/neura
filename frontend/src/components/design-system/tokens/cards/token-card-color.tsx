"use client";

/**
 * Editable color token card. The live data uses `{l, c, h, a, hex_fallback}`
 * (OKLCH primary) while the spec example uses `{hex, rgb, value}` — we accept
 * both shapes. On blur of the hex input we PATCH `{value: {...prev, hex}}`
 * (and update `hex_fallback` if it was present in the original payload so
 * the OKLCH renderer keeps working).
 */

import { useCallback, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

function pickHex(value: Record<string, unknown>): string {
  // NEURA-533 item 6: seed rows in prod use shapes we don't anticipate
  // here (e.g. `value: { oklch: "oklch(0.55 0.22 280)" }` or
  // `value: "var(--accent)"`). When the candidate isn't a real hex
  // string we still want the swatch to render *something* the
  // designer can recognise — so we expose every candidate the row
  // could carry and let the parser keep its strict validation
  // separately. The order below mirrors the most-→-least canonical
  // hex location in the seed corpus.
  const candidate =
    (value.hex_fallback as string | undefined) ??
    (value.hex as string | undefined) ??
    (typeof value.value === "string" ? (value.value as string) : undefined) ??
    (value.fallback as string | undefined) ??
    "";
  return candidate.trim();
}

function normaliseHex(input: string): string | null {
  const trimmed = input.trim();
  if (!trimmed) return null;
  // Strip a `--…` CSS-var leading dash chain so `var(--accent)` rows
  // don't get a stray hash prepended; if the value is non-hex we
  // simply return null and let the swatch fall back.
  if (trimmed.startsWith("var(") || trimmed.includes("oklch(")) return null;
  const withHash = trimmed.startsWith("#") ? trimmed : `#${trimmed}`;
  return /^#[0-9a-fA-F]{3,8}$/.test(withHash) ? withHash : null;
}

export function TokenCardColor({ token, onMutate }: Props) {
  const initialValue = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  const [hex, setHex] = useState<string>(() => pickHex(initialValue));
  const [syncedValue, setSyncedValue] = useState(token.value);
  // Re-derive local state when the upstream `value` snapshot changes — the
  // "Adjusting state when a prop changes" idiom from the React docs. Avoids
  // an effect (which would trigger a cascading render).
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setHex(pickHex((token.value ?? {}) as Record<string, unknown>));
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const persist = useCallback(
    async (next: string) => {
      const norm = normaliseHex(next);
      if (!norm) return;
      if (norm.toLowerCase() === (pickHex(initialValue) ?? "").toLowerCase()) {
        return;
      }
      const nextValue: Record<string, unknown> = { ...initialValue, hex: norm };
      // Maintain `hex_fallback` for the existing OKLCH renderer when the
      // server originally stored that shape.
      if ("hex_fallback" in initialValue) {
        nextValue.hex_fallback = norm;
      }
      await save(nextValue);
    },
    [initialValue, save],
  );

  /*
   * NEURA-533 item 6: the swatch background tries the normalised hex
   * first (the strict #RRGGBB path the live audit was failing on), and
   * if that returns null it falls through to the raw value the row
   * stored — supporting `var(--accent)` / `oklch(…)` / `rgb(…)` seed
   * shapes without forcing a backfill of every token. The browser
   * silently no-ops on truly invalid values, which is the right
   * failure mode for unknown future shapes.
   */
  const swatchBackground = normaliseHex(hex) ?? (hex || "transparent");
  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-3">
          <div
            className="h-14 w-14 shrink-0 rounded-md border shadow-inner"
            style={{ background: swatchBackground }}
            aria-label={`Swatch ${hex}`}
            data-testid={`token-card-${token.name}-swatch`}
          />
          {/*
           * NEURA-533 item 6: the live audit caught `#7c3a` (4 chars
           * visible) because the parent flex column let the hex input
           * shrink to a sub-7-char width. `min-w-[9ch]` on the wrapper
           * plus `min-w-[9ch]` on the input itself guarantees that a
           * full `#RRGGBB` value renders without truncation even on
           * the densest right-rail layout.
           */}
          <div className="flex min-w-[9ch] flex-1 flex-col gap-1">
            <label
              htmlFor={`hex-${token.id}`}
              className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Hex
            </label>
            <Input
              id={`hex-${token.id}`}
              type="text"
              value={hex}
              onChange={(e) => setHex(e.target.value)}
              onBlur={() => persist(hex)}
              placeholder="#7c3aed"
              spellCheck={false}
              autoComplete="off"
              // Phase 17: ``h-11`` on phone keeps the hex field tappable
              // for designers editing tokens on the go.
              // NEURA-533: ``min-w-[9ch]`` so `#RRGGBB` (and `#RRGGBBAA`)
              // never gets clipped by a too-narrow column.
              className="h-11 min-w-[9ch] font-mono text-base sm:h-8 sm:text-xs"
              data-testid={`token-card-${token.name}-hex-input`}
            />
          </div>
          <div className="flex flex-col items-center gap-1">
            <label
              htmlFor={`picker-${token.id}`}
              className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
            >
              Pick
            </label>
            <input
              id={`picker-${token.id}`}
              type="color"
              value={normaliseHex(hex) ?? "#000000"}
              onChange={(e) => setHex(e.target.value)}
              onBlur={() => persist(hex)}
              // Phase 17: ``h-11 w-11`` so the OS color picker is
              // tappable; compact ``h-8 w-10`` on ``md+``.
              className="h-11 w-11 cursor-pointer rounded-md border bg-background sm:h-8 sm:w-10"
              data-testid={`token-card-${token.name}-picker`}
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
