"use client";

/**
 * Family-specific token previews. One renderer per family, each driven
 * by the JSON `value` shape documented in `family-constants.ts`. Every
 * renderer must tolerate missing keys gracefully — if the row is malformed
 * we fall back to a "value unrenderable" pill so the card never crashes.
 *
 * The Inspector lens reuses these renderers via `<TokenPreview>` so the
 * visualisations stay consistent across the IDE.
 */

import { useEffect, useState } from "react";
import { HelpCircle } from "lucide-react";

import { cn } from "@/lib/utils";
import type { Token } from "@/lib/design-system/types";

import { getFamilyMeta } from "./family-constants";

interface RendererProps {
  token: Token;
  /** Optional density adjustment — cards vs. drawer headers. */
  size?: "sm" | "md";
}

// ----------------------------------------------------------------------
// Helpers
// ----------------------------------------------------------------------

function pickNumber(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function pickString(value: unknown, fallback: string): string {
  return typeof value === "string" ? value : fallback;
}

function Unrenderable({ reason }: { reason: string }) {
  return (
    <div
      role="img"
      aria-label="value cannot be rendered"
      className="flex items-center gap-2 rounded-md border border-dashed bg-muted/30 px-3 py-2 text-[11px] text-muted-foreground"
    >
      <HelpCircle className="h-3.5 w-3.5" aria-hidden />
      <span>{reason}</span>
    </div>
  );
}

// ----------------------------------------------------------------------
// Per-family renderers
// ----------------------------------------------------------------------

export function ColorRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const hex = pickString(v.hex_fallback ?? v.hex, "");
  const l = pickNumber(v.l, NaN);
  const c = pickNumber(v.c, NaN);
  const h = pickNumber(v.h, NaN);
  const a = pickNumber(v.a, 1);
  if (!hex) return <Unrenderable reason="missing hex_fallback" />;
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "relative w-full overflow-hidden rounded-md border shadow-inner",
          size === "sm" ? "h-16" : "h-24",
        )}
        style={{ backgroundColor: hex }}
        aria-label={`Swatch ${hex}`}
      >
        <div className="absolute right-1.5 bottom-1.5 rounded bg-black/45 px-1.5 py-0.5 font-mono text-[10px] text-white">
          {hex.toUpperCase()}
        </div>
      </div>
      <dl className="grid grid-cols-4 gap-x-2 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="L" value={Number.isFinite(l) ? l.toFixed(2) : "—"} />
        <Stat label="C" value={Number.isFinite(c) ? c.toFixed(2) : "—"} />
        <Stat label="H" value={Number.isFinite(h) ? Math.round(h).toString() : "—"} />
        <Stat label="α" value={a.toFixed(2)} />
      </dl>
    </div>
  );
}

export function TypographyRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const family = pickString(v.family, "Inter");
  const weight = pickNumber(v.weight, 400);
  const sizePx = pickNumber(v.size_px, 16);
  const lineHeight = pickNumber(v.line_height, 1.5);
  const letterSpacing = pickString(v.letter_spacing, "0");
  return (
    <div className="flex flex-col gap-2">
      <div
        className="rounded-md border bg-card/40 px-3 py-3 text-foreground"
        style={{
          fontFamily: family,
          fontWeight: weight,
          fontSize: `${Math.min(sizePx, size === "sm" ? 18 : 28)}px`,
          lineHeight: String(lineHeight),
          letterSpacing,
        }}
      >
        The quick brown fox
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="family" value={family} />
        <Stat label="weight" value={String(weight)} />
        <Stat label="size" value={`${sizePx}px`} />
        <Stat label="line" value={String(lineHeight)} />
      </dl>
    </div>
  );
}

export function SpacingRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const px = pickNumber(v.px, NaN);
  const rem = pickNumber(v.rem, NaN);
  if (!Number.isFinite(px)) return <Unrenderable reason="missing px" />;
  const widthPct = Math.min(95, (px / 64) * 100);
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "flex items-center rounded-md border bg-muted/30",
          size === "sm" ? "h-12 px-2" : "h-16 px-3",
        )}
      >
        <div
          className="h-3 rounded-sm bg-foreground"
          style={{ width: `${widthPct}%`, minWidth: 4 }}
          aria-label={`Spacing bar ${px}px`}
        />
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="px" value={`${px}`} />
        <Stat label="rem" value={Number.isFinite(rem) ? rem.toFixed(3) : "—"} />
      </dl>
    </div>
  );
}

export function RadiusRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const px = pickNumber(v.px, NaN);
  if (!Number.isFinite(px)) return <Unrenderable reason="missing px" />;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-center rounded-md border bg-muted/20 p-3">
        <div
          className={cn(
            "bg-foreground/85 shadow-inner",
            size === "sm" ? "h-12 w-12" : "h-16 w-16",
          )}
          style={{ borderRadius: `${Math.min(px, 9999)}px` }}
          aria-label={`Radius ${px}px`}
        />
      </div>
      <dl className="grid grid-cols-1 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="radius" value={`${px}px`} />
      </dl>
    </div>
  );
}

export function ShadowRenderer({ token, size = "md" }: RendererProps) {
  const raw = token.value;
  const layers = Array.isArray(raw) ? raw : [raw];
  const css = layers
    .map((layer) => {
      const l = (layer ?? {}) as Record<string, unknown>;
      const x = pickNumber(l.x, 0);
      const y = pickNumber(l.y, 0);
      const blur = pickNumber(l.blur, 0);
      const spread = pickNumber(l.spread, 0);
      const color = pickString(l.color, "#0000001a");
      const inset = l.inset === true;
      return `${inset ? "inset " : ""}${x}px ${y}px ${blur}px ${spread}px ${color}`;
    })
    .join(", ");
  return (
    <div className="flex flex-col gap-2">
      <div className="rounded-md border bg-muted/20 p-4">
        <div
          className={cn(
            "rounded-md bg-card",
            size === "sm" ? "h-10" : "h-16",
          )}
          style={{ boxShadow: css }}
          aria-label="Shadow preview"
        />
      </div>
      <code className="line-clamp-2 break-all rounded bg-muted/40 px-2 py-1 font-mono text-[10px] text-muted-foreground">
        box-shadow: {css};
      </code>
    </div>
  );
}

export function MotionRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const duration = pickNumber(v.duration_ms, 200);
  const easing = pickString(v.easing, "ease-in-out");
  const [phase, setPhase] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => {
      setPhase((p) => (p + 1) % 2);
    }, Math.max(400, duration + 200));
    return () => window.clearInterval(id);
  }, [duration]);
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "relative overflow-hidden rounded-md border bg-muted/20",
          size === "sm" ? "h-12" : "h-16",
        )}
      >
        <div
          className="absolute top-1/2 h-3 w-3 -translate-y-1/2 rounded-full bg-foreground"
          style={{
            left: phase === 0 ? "8px" : "calc(100% - 20px)",
            transition: `left ${duration}ms ${easing}`,
          }}
          aria-label="Motion preview dot"
        />
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="dur" value={`${duration}ms`} />
        <Stat label="ease" value={easing} />
      </dl>
    </div>
  );
}

export function OpacityRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const value = pickNumber(v.value, NaN);
  if (!Number.isFinite(value)) return <Unrenderable reason="missing value" />;
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "relative overflow-hidden rounded-md border bg-[linear-gradient(45deg,#f1f1f1_25%,transparent_25%,transparent_75%,#f1f1f1_75%),linear-gradient(45deg,#f1f1f1_25%,transparent_25%,transparent_75%,#f1f1f1_75%)] bg-[length:12px_12px] bg-[position:0_0,6px_6px]",
          size === "sm" ? "h-12" : "h-16",
        )}
      >
        <div
          className="h-full w-full bg-foreground"
          style={{ opacity: value }}
          aria-label={`Opacity ${value}`}
        />
      </div>
      <dl className="grid grid-cols-1 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="α" value={`${(value * 100).toFixed(0)}%`} />
      </dl>
    </div>
  );
}

export function ZIndexRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const value = pickNumber(v.value, NaN);
  if (!Number.isFinite(value)) return <Unrenderable reason="missing value" />;
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "relative overflow-hidden rounded-md border bg-muted/20",
          size === "sm" ? "h-12" : "h-16",
        )}
      >
        <div className="absolute bottom-1 left-3 h-6 w-12 rounded-sm border border-foreground/30 bg-card" />
        <div className="absolute bottom-3 left-7 h-6 w-12 rounded-sm border border-foreground/40 bg-card/80" />
        <div className="absolute bottom-5 left-11 h-6 w-12 rounded-sm border border-foreground bg-foreground/90 shadow-md" />
      </div>
      <dl className="grid grid-cols-1 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="z" value={String(value)} />
      </dl>
    </div>
  );
}

export function BreakpointRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const min = pickNumber(v.min_px, NaN);
  const max = pickNumber(v.max_px, NaN);
  if (!Number.isFinite(min)) return <Unrenderable reason="missing min_px" />;
  const widthPct = Math.min(95, (min / 1920) * 100);
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "flex items-end rounded-md border bg-muted/20 p-2",
          size === "sm" ? "h-12" : "h-16",
        )}
      >
        <div
          className="h-full rounded-sm bg-foreground/85"
          style={{ width: `${widthPct}%`, minWidth: 8 }}
          aria-label={`Breakpoint ${min}px`}
        />
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="min" value={`${min}px`} />
        <Stat label="max" value={Number.isFinite(max) ? `${max}px` : "∞"} />
      </dl>
    </div>
  );
}

export function IconRenderer({ token, size = "md" }: RendererProps) {
  const v = token.value as Record<string, unknown>;
  const type = pickString(v.type, "svg");
  const sourceUrl = pickString(v.source_url ?? v.fallback_url, "");
  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "flex items-center justify-center rounded-md border bg-muted/20",
          size === "sm" ? "h-12" : "h-16",
        )}
      >
        {sourceUrl ? (
          // eslint-disable-next-line @next/next/no-img-element -- arbitrary external CDN; next/image would require domain config we don't own.
          <img
            src={sourceUrl}
            alt={`Icon ${token.name}`}
            className="h-6 w-6 object-contain"
            onError={(e) => {
              (e.target as HTMLImageElement).style.display = "none";
            }}
          />
        ) : (
          <HelpCircle className="h-6 w-6 text-muted-foreground/60" aria-hidden />
        )}
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
        <Stat label="type" value={type} />
        <Stat
          label="src"
          value={sourceUrl ? truncate(sourceUrl, 14) : "—"}
        />
      </dl>
    </div>
  );
}

// ----------------------------------------------------------------------
// Generic router
// ----------------------------------------------------------------------

const RENDERERS: Record<string, React.ComponentType<RendererProps>> = {
  color: ColorRenderer,
  typography: TypographyRenderer,
  spacing: SpacingRenderer,
  radius: RadiusRenderer,
  shadow: ShadowRenderer,
  motion: MotionRenderer,
  opacity: OpacityRenderer,
  z_index: ZIndexRenderer,
  breakpoint: BreakpointRenderer,
  icon: IconRenderer,
};

export function TokenPreview({ token, size = "md" }: RendererProps) {
  const Comp = RENDERERS[token.family];
  if (!Comp) {
    return <Unrenderable reason={`unknown family ${token.family}`} />;
  }
  return <Comp token={token} size={size} />;
}

// ----------------------------------------------------------------------
// Local helpers
// ----------------------------------------------------------------------

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex min-w-0 items-baseline gap-1">
      <dt className="shrink-0 text-muted-foreground/60">{label}</dt>
      <dd className="truncate text-foreground/80">{value}</dd>
    </div>
  );
}

function truncate(s: string, n: number): string {
  if (s.length <= n) return s;
  return `${s.slice(0, n - 1)}…`;
}

// Re-exported for the Inspector lens & the empty-state placeholders.
export function FamilyExampleRow({ family }: { family: string }) {
  const meta = getFamilyMeta(family);
  return (
    <div className="text-[11px] text-muted-foreground">
      Example token: <code className="font-mono">{meta.family}.{meta.exampleName}</code>
    </div>
  );
}
