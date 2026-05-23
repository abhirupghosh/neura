"use client";

/**
 * Shared editor for token families that boil down to a single number + unit.
 * Powers `spacing`, `radius`, and `breakpoint` — three families that store
 * either `{px: number, rem?: number}` (live) or `{value: "16px"}` (spec).
 *
 * On blur we PATCH `{value: {px, rem}}` so we stay compatible with the
 * existing OKLCH-era renderer. Number + unit dropdown.
 */

import { useCallback, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

const UNITS = ["px", "rem", "em", "%"] as const;
type Unit = (typeof UNITS)[number];

interface Props {
  token: Token;
  onMutate: () => void;
  /** Optional preview renderer for the family. */
  renderPreview?: (px: number) => React.ReactNode;
  /** Render a `min` + `max` pair (used for breakpoints). */
  pair?: boolean;
}

interface Parsed {
  num: number;
  unit: Unit;
}

function parseValue(v: Record<string, unknown>, primary: "px" | "min_px"): Parsed {
  const raw = v[primary];
  if (typeof raw === "number" && Number.isFinite(raw)) {
    return { num: raw, unit: "px" };
  }
  const fallback = v.value;
  if (typeof fallback === "string") {
    const m = fallback.trim().match(/^(-?[\d.]+)\s*(px|rem|em|%)?$/);
    if (m) {
      const num = Number.parseFloat(m[1]);
      const unit = (m[2] as Unit | undefined) ?? "px";
      return { num: Number.isFinite(num) ? num : 0, unit };
    }
  }
  if (typeof fallback === "number") return { num: fallback, unit: "px" };
  return { num: 0, unit: "px" };
}

function toPx(parsed: Parsed): number {
  if (parsed.unit === "px") return parsed.num;
  if (parsed.unit === "rem" || parsed.unit === "em") return parsed.num * 16;
  return parsed.num; // % left as-is for unknown contexts
}

export function TokenCardScalarUnit({
  token,
  onMutate,
  renderPreview,
  pair = false,
}: Props) {
  const initial = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  const primaryKey: "px" | "min_px" = pair ? "min_px" : "px";
  const [primary, setPrimary] = useState<Parsed>(() => parseValue(initial, primaryKey));
  const [secondary, setSecondary] = useState<Parsed | null>(() =>
    pair && typeof initial.max_px === "number"
      ? { num: initial.max_px as number, unit: "px" }
      : pair
        ? { num: 0, unit: "px" }
        : null,
  );
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setPrimary(parseValue((token.value ?? {}) as Record<string, unknown>, primaryKey));
    if (pair) {
      const v = (token.value ?? {}) as Record<string, unknown>;
      setSecondary(
        typeof v.max_px === "number"
          ? { num: v.max_px as number, unit: "px" }
          : { num: 0, unit: "px" },
      );
    }
  }

  const commit = useCallback(async () => {
    const px = toPx(primary);
    if (pair) {
      const maxPx = secondary ? toPx(secondary) : null;
      const next: Record<string, unknown> = {
        ...initial,
        min_px: px,
        max_px: maxPx,
        value: `${primary.num}${primary.unit}`,
      };
      const sameMin = (initial.min_px as number | undefined) === px;
      const sameMax = (initial.max_px as number | null | undefined) === maxPx;
      if (sameMin && sameMax) return;
      await save(next);
      return;
    }
    const rem = primary.unit === "rem" ? primary.num : px / 16;
    const next: Record<string, unknown> = {
      ...initial,
      px,
      rem,
      value: `${primary.num}${primary.unit}`,
    };
    if ((initial.px as number | undefined) === px) return;
    await save(next);
  }, [primary, secondary, pair, initial, save]);

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        {renderPreview ? (
          <div data-testid={`token-card-${token.name}-preview`}>
            {renderPreview(toPx(primary))}
          </div>
        ) : null}

        <div className="flex items-end gap-2">
          <NumberAndUnit
            id={`primary-${token.id}`}
            label={pair ? "Min" : "Value"}
            parsed={primary}
            onChange={setPrimary}
            onCommit={commit}
            testIdBase={`token-card-${token.name}-primary`}
          />
          {pair && secondary ? (
            <NumberAndUnit
              id={`secondary-${token.id}`}
              label="Max"
              parsed={secondary}
              onChange={setSecondary}
              onCommit={commit}
              testIdBase={`token-card-${token.name}-secondary`}
            />
          ) : null}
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

function NumberAndUnit(props: {
  id: string;
  label: string;
  parsed: Parsed;
  onChange: (next: Parsed) => void;
  onCommit: () => void;
  testIdBase?: string;
}) {
  return (
    <div className="flex flex-1 flex-col gap-1">
      <label
        htmlFor={props.id}
        className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
      >
        {props.label}
      </label>
      <div className="flex items-center gap-1">
        <Input
          id={props.id}
          type="number"
          value={Number.isFinite(props.parsed.num) ? props.parsed.num : 0}
          onChange={(e) =>
            props.onChange({
              ...props.parsed,
              num: Number.parseFloat(e.target.value || "0"),
            })
          }
          onBlur={props.onCommit}
          // Phase 17: ``h-11`` on phone so number + unit pair both pass
          // the 44px tap floor without crushing the desktop chrome.
          className="h-11 flex-1 text-base sm:h-7 sm:text-xs"
          data-testid={props.testIdBase ? `${props.testIdBase}-num` : undefined}
        />
        <select
          aria-label={`${props.label} unit`}
          value={props.parsed.unit}
          onChange={(e) => {
            const next = { ...props.parsed, unit: e.target.value as Unit };
            props.onChange(next);
          }}
          onBlur={props.onCommit}
          className="h-11 rounded-md border bg-background px-1 text-base sm:h-7 sm:text-xs"
          data-testid={props.testIdBase ? `${props.testIdBase}-unit` : undefined}
        >
          {UNITS.map((u) => (
            <option key={u} value={u}>
              {u}
            </option>
          ))}
        </select>
      </div>
    </div>
  );
}
