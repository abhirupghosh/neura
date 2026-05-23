"use client";

/**
 * Editable typography token card. Live shape: `{family, weight, size_px,
 * line_height, letter_spacing}`; spec shape: `{family, size, weight,
 * lineHeight}`. We accept either and write back the union so we don't
 * destroy fields we didn't render.
 */

import { useCallback, useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import type { Token } from "@/lib/design-system/types";

import { TokenCardShell, useTokenValueWriter } from "./token-card-shell";

interface Props {
  token: Token;
  onMutate: () => void;
}

interface Fields {
  family: string;
  size: number;
  weight: number;
  lineHeight: number;
}

function pickFields(v: Record<string, unknown>): Fields {
  const family =
    (typeof v.family === "string" && v.family) ||
    (typeof v.fontFamily === "string" && v.fontFamily) ||
    "Inter";
  const size =
    typeof v.size_px === "number"
      ? v.size_px
      : typeof v.size === "number"
        ? v.size
        : typeof v.size === "string" && Number.parseFloat(v.size)
          ? Number.parseFloat(v.size)
          : 16;
  const weight = typeof v.weight === "number" ? v.weight : 400;
  const lineHeight =
    typeof v.line_height === "number"
      ? v.line_height
      : typeof v.lineHeight === "number"
        ? v.lineHeight
        : 1.5;
  return { family, size, weight, lineHeight };
}

export function TokenCardTypography({ token, onMutate }: Props) {
  const initial = useMemo(
    () => (token.value ?? {}) as Record<string, unknown>,
    [token.value],
  );
  const [fields, setFields] = useState<Fields>(() => pickFields(initial));
  const [syncedValue, setSyncedValue] = useState(token.value);
  if (syncedValue !== token.value) {
    setSyncedValue(token.value);
    setFields(pickFields((token.value ?? {}) as Record<string, unknown>));
  }
  const { save, saving, writeError } = useTokenValueWriter(token, onMutate);

  const persist = useCallback(
    async (next: Fields) => {
      const before = pickFields(initial);
      const unchanged =
        before.family === next.family &&
        before.size === next.size &&
        before.weight === next.weight &&
        before.lineHeight === next.lineHeight;
      if (unchanged) return;
      const nextValue: Record<string, unknown> = {
        ...initial,
        family: next.family,
        weight: next.weight,
        size_px: next.size,
        line_height: next.lineHeight,
      };
      // Mirror the spec shape too so consumers reading either contract work.
      nextValue.size = next.size;
      nextValue.lineHeight = next.lineHeight;
      await save(nextValue);
    },
    [initial, save],
  );

  return (
    <TokenCardShell token={token} onMutate={onMutate}>
      <div className="flex flex-col gap-3">
        <div
          className="rounded-md border bg-card/40 px-3 py-3"
          style={{
            fontFamily: fields.family,
            fontWeight: fields.weight,
            fontSize: `${Math.min(fields.size, 28)}px`,
            lineHeight: String(fields.lineHeight),
          }}
          data-testid={`token-card-${token.name}-preview`}
        >
          The quick brown fox
        </div>
        {/* Phase 17 / NEURA-530: stack to one column on phone so the four
            typography inputs don't crowd a narrow card; revert to the
            two-up grid on ``md+``. */}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <Field
            id={`family-${token.id}`}
            label="Family"
            value={fields.family}
            onChange={(family) => setFields((f) => ({ ...f, family }))}
            onCommit={() => persist(fields)}
            testId={`token-card-${token.name}-family`}
          />
          <Field
            id={`weight-${token.id}`}
            label="Weight"
            value={String(fields.weight)}
            type="number"
            onChange={(raw) =>
              setFields((f) => ({
                ...f,
                weight: Number.isFinite(Number.parseInt(raw, 10))
                  ? Number.parseInt(raw, 10)
                  : f.weight,
              }))
            }
            onCommit={() => persist(fields)}
            testId={`token-card-${token.name}-weight`}
          />
          <Field
            id={`size-${token.id}`}
            label="Size (px)"
            value={String(fields.size)}
            type="number"
            onChange={(raw) =>
              setFields((f) => ({
                ...f,
                size: Number.isFinite(Number.parseFloat(raw))
                  ? Number.parseFloat(raw)
                  : f.size,
              }))
            }
            onCommit={() => persist(fields)}
            testId={`token-card-${token.name}-size`}
          />
          <Field
            id={`lh-${token.id}`}
            label="Line height"
            value={String(fields.lineHeight)}
            type="number"
            onChange={(raw) =>
              setFields((f) => ({
                ...f,
                lineHeight: Number.isFinite(Number.parseFloat(raw))
                  ? Number.parseFloat(raw)
                  : f.lineHeight,
              }))
            }
            onCommit={() => persist(fields)}
            testId={`token-card-${token.name}-lineheight`}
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

function Field(props: {
  id: string;
  label: string;
  value: string;
  type?: string;
  onChange: (next: string) => void;
  onCommit: () => void;
  testId?: string;
}) {
  return (
    <div className="flex flex-col gap-1">
      <label
        htmlFor={props.id}
        className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
      >
        {props.label}
      </label>
      <Input
        id={props.id}
        type={props.type ?? "text"}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        onBlur={() => props.onCommit()}
        spellCheck={false}
        autoComplete="off"
        // Phase 17: ``h-11`` on phone, ``h-7`` on ``md+`` so density
        // doesn't regress on desktop.
        className="h-11 text-base sm:h-7 sm:text-xs"
        data-testid={props.testId}
      />
    </div>
  );
}
