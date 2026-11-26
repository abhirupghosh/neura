"use client";

import { type CSSProperties } from "react";

import { cn } from "@/lib/utils";

/**
 * 100% stacked horizontal bars: how a whole splits into parts (session
 * outcomes, review-comment causes). One bar per series ("You", "Team
 * median", "Top third"…), the same segments in the same order and colour
 * on every bar so they compare at a glance.
 *
 * Segments and legend entries are buttons when `onSelect` is given; the
 * legend carries the numbers, so nothing is conveyed by colour alone.
 *
 * A `reference` series (e.g. team medians) is NOT a split of a whole: its
 * values are independent, so it is never normalised into a 100% bar. It
 * renders as a row of labelled reference marks with the raw values.
 *
 * A null / missing value means "suppressed" (e.g. n < 5), not zero. A bar
 * whose values are all suppressed renders a muted "Not enough data" track;
 * partly suppressed bars split only the known values and print "n/a" for
 * the rest.
 */

export interface ShareSegment {
  key: string;
  label: string;
  /** Greyed (e.g. "not linked"). */
  muted?: boolean;
}

export interface ShareSeries {
  name: string;
  /** Values by segment key; normalised to 100% per bar. null = suppressed. */
  values: Record<string, number | null | undefined>;
  /** Independent reference values (e.g. team medians): shown raw, never normalised. */
  reference?: boolean;
}

interface Props {
  segments: ShareSegment[];
  series: ShareSeries[];
  label: string;
  onSelect?: (key: string) => void;
  selectedKey?: string | null;
  colorFor?: (index: number, segment: ShareSegment) => string;
  /** Match the compact insight bars: a thin track instead of a tall slab. */
  dense?: boolean;
  className?: string;
  "data-testid"?: string;
}

const SLOTS = 6;
function defaultColor(i: number, s: ShareSegment): string {
  return s.muted ? "var(--muted-foreground)" : `var(--chart-person-${(i % SLOTS) + 1})`;
}

const known = (v: number | null | undefined): v is number => typeof v === "number" && Number.isFinite(v);

/** Per-segment share of the bar (null = suppressed); all-null means no data. */
export function shares(values: ShareSeries["values"], segments: ShareSegment[]): (number | null)[] {
  const raw = segments.map((s) => {
    const v = values[s.key];
    return known(v) ? Math.max(0, v) : null;
  });
  const total = raw.reduce<number>((a, b) => a + (b ?? 0), 0);
  return total > 0 ? raw.map((v) => (v === null ? null : (v / total) * 100)) : raw;
}

/** Raw values for a reference series (clamped at 0, never normalised). */
function rawValues(values: ShareSeries["values"], segments: ShareSegment[]): (number | null)[] {
  return segments.map((s) => {
    const v = values[s.key];
    return known(v) ? Math.max(0, v) : null;
  });
}

const fmt = (v: number | null) => (v === null ? "n/a" : `${Math.round(v)}%`);
export const NOT_ENOUGH_DATA = "Not enough data";

export function ShareBar({
  segments,
  series,
  label,
  onSelect,
  selectedKey,
  colorFor = defaultColor,
  dense = false,
  className,
  "data-testid": testId,
}: Props) {
  const perSeries = series.map((s) => ({
    name: s.name,
    reference: !!s.reference,
    pcts: s.reference ? rawValues(s.values, segments) : shares(s.values, segments),
  }));
  const showNames = series.length > 1;
  const rowCls = cn(
    "grid items-center gap-3 text-xs",
    showNames ? "grid-cols-[minmax(0,6.5rem)_minmax(0,1fr)]" : "grid-cols-1",
  );
  return (
    <div
      className={cn("flex min-w-0", dense ? "h-8 flex-row items-center gap-3" : "flex-col gap-3", className)}
      data-testid={testId}
    >
      <div role="group" aria-label={label} className={cn("flex min-w-0 flex-col gap-2", dense && "flex-1")}>
        {perSeries.map(({ name, pcts, reference }) => {
          const nameEl = showNames ? <span className="truncate text-muted-foreground" title={name}>{name}</span> : null;
          if (reference) {
            return (
              <div key={name} className={rowCls} data-slot="share-reference">
                {nameEl}
                <ul className="flex flex-wrap gap-x-3 gap-y-1" aria-label={`${name} (reference values, not a split)`}>
                  {segments.map((seg, i) => (
                    <li key={seg.key} className="inline-flex items-center gap-1.5" data-slot="share-reference-mark">
                      <span aria-hidden className="inline-block h-3 w-0.5 rounded-full swatch-var" style={{ "--swatch": colorFor(i, seg) } as CSSProperties} />
                      <span className="text-muted-foreground">{seg.label}</span>
                      <span className="feel-tabular text-foreground/85">{fmt(pcts[i])}</span>
                    </li>
                  ))}
                </ul>
              </div>
            );
          }
          if (pcts.every((v) => v === null)) {
            return (
              <div key={name} className={rowCls}>
                {nameEl}
                <div
                  data-slot="share-suppressed"
                  className="flex h-5 w-full items-center rounded-md border border-dashed bg-muted/40 px-2 text-2xs text-muted-foreground"
                >
                  {NOT_ENOUGH_DATA}
                </div>
              </div>
            );
          }
          return (
          <div key={name} className={rowCls}>
            {nameEl}
            <div className={cn("flex w-full overflow-hidden bg-muted", dense ? "h-1.5 rounded-sm" : "h-5 rounded-md")}>
              {segments.map((seg, i) => {
                const w = pcts[i];
                if (w === null || w <= 0) return null;
                const segmentStyle = {
                  "--size": `${w}%`,
                  "--swatch": colorFor(i, seg),
                } as CSSProperties;
                const text = `${name}: ${seg.label} ${fmt(w)}`;
                const cls = cn(
                  "h-full w-var swatch-var border-r border-card last:border-r-0 transition-fade duration-150",
                  selectedKey && selectedKey !== seg.key && "opacity-45",
                );
                return onSelect ? (
                  <button
                    key={seg.key}
                    type="button"
                    className={cn(cls, "cursor-pointer outline-none hover:opacity-85 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring")}
                    style={segmentStyle}
                    aria-label={`${text}. Show examples`}
                    onClick={() => onSelect(seg.key)}
                    // The legend below is the keyboard path; one tab stop per segment.
                    tabIndex={-1}
                    data-slot="share-segment"
                  />
                ) : (
                  <span key={seg.key} className={cls} style={segmentStyle} title={text} data-slot="share-segment" />
                );
              })}
            </div>
          </div>
          );
        })}
      </div>
      <ul
        className={cn("flex gap-x-1 gap-y-1 text-xs", dense ? "shrink-0 flex-nowrap" : "flex-wrap")}
        aria-label={`${label} legend`}
      >
        {segments.map((seg, i) => {
          const bars = perSeries.filter((s) => !s.reference);
          const values = bars
            .map((s) => (s.pcts.every((v) => v === null) ? "n/a" : fmt(s.pcts[i])))
            .join(" · ");
          const content = (
            <>
              <span aria-hidden className="inline-block size-2.5 shrink-0 rounded-sm swatch-var" style={{ "--swatch": colorFor(i, seg) } as CSSProperties} />
              <span className={cn(seg.muted ? "text-muted-foreground" : "text-foreground/85")}>{seg.label}</span>
              <span className="feel-tabular text-muted-foreground">{values}</span>
            </>
          );
          const cls = "inline-flex items-center gap-1.5 rounded-md px-1.5 py-1";
          return (
            <li key={seg.key}>
              {onSelect ? (
                <button
                  type="button"
                  onClick={() => onSelect(seg.key)}
                  aria-pressed={selectedKey === seg.key}
                  className={cn(cls, "outline-none transition-bg duration-150 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring", selectedKey === seg.key && "bg-muted")}
                >
                  {content}
                </button>
              ) : (
                <span className={cls}>{content}</span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
