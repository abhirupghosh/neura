"use client";

import type { CSSProperties, ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * Ranked horizontal bars: one row per key, label left, bar middle, value
 * right. Used where labels are long (repo paths, prompt criteria, review
 * causes) and a vertical bar chart's axis would collide them.
 *
 * Optional per row:
 *  - `compareValue` — a second, thinner bar under the main one (e.g. "your
 *    bottom third" against "your top third").
 *  - `ghost` — a faint vertical tick at the team median. Never a bar: the
 *    team is context, not a competitor.
 *  - `muted` — greyed row (not enough data, not linked).
 *
 * With `onSelect`, each row is a `<button>` (keyboard + screen reader
 * reachable) that reports its key; `selectedKey` marks the open one.
 */

export interface BarListItem {
  key: string;
  label: string;
  value: number | null;
  compareValue?: number | null;
  ghost?: number | null;
  /** Greyed out; the value column shows `note` when given. */
  muted?: boolean;
  note?: string;
  /** Extra inline content after the value (e.g. a "1.6×" lift chip). */
  adornment?: ReactNode;
}

interface Props {
  items: BarListItem[];
  /** Accessible name for the list. */
  label: string;
  /** Scale maximum; default is the largest value / compare / ghost. */
  max?: number;
  formatValue?: (v: number | null) => string;
  onSelect?: (key: string) => void;
  selectedKey?: string | null;
  /** Main bar colour (a CSS colour/var). */
  color?: string;
  compareColor?: string;
  /** Series names, used in each row's accessible label and the legend. */
  valueName?: string;
  compareName?: string;
  ghostName?: string;
  /** Show a small legend when compare bars or ghost ticks are present. */
  legend?: boolean;
  /** Tighter rows and a narrower label column (Overview cards). */
  dense?: boolean;
  className?: string;
  "data-testid"?: string;
}

const DEFAULT_COLOR = "var(--chart-person-1)";
const DEFAULT_COMPARE = "var(--muted-foreground)";

function defaultFormat(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return "—";
  return Math.abs(v) >= 100 ? Math.round(v).toLocaleString() : String(Math.round(v * 10) / 10);
}

const pct = (v: number, max: number) => `${Math.max(0, Math.min(100, (v / max) * 100))}%`;
const finite = (v: number | null | undefined): v is number =>
  typeof v === "number" && Number.isFinite(v);

export function BarList({
  items,
  label,
  max,
  formatValue = defaultFormat,
  onSelect,
  selectedKey,
  color = DEFAULT_COLOR,
  compareColor = DEFAULT_COMPARE,
  valueName,
  compareName = "Compare",
  ghostName = "Team median",
  legend = true,
  dense = false,
  className,
  "data-testid": testId,
}: Props) {
  const scaleMax =
    max ??
    Math.max(
      1e-9,
      ...items.flatMap((i) => [i.value, i.compareValue, i.ghost].filter(finite)),
    );
  const hasCompare = items.some((i) => finite(i.compareValue));
  const hasGhost = items.some((i) => finite(i.ghost));
  const grid = dense
    ? "grid-cols-[minmax(0,7.5rem)_minmax(0,1fr)_3rem]"
    : "grid-cols-[minmax(0,9rem)_minmax(0,1fr)_minmax(3.5rem,auto)] sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)_minmax(4.5rem,auto)]";

  return (
    <div className={cn("flex min-w-0 flex-col gap-2", className)}>
      <ol aria-label={label} data-testid={testId} className={cn("flex flex-col", dense ? "gap-1" : "gap-1.5")}>
        {items.map((item) => {
          const valueText = item.muted && item.note ? item.note : formatValue(item.value);
          const parts = [
            `${item.label}: ${valueName ? `${valueName} ` : ""}${valueText}`,
            finite(item.compareValue) ? `${compareName} ${formatValue(item.compareValue)}` : null,
            finite(item.ghost) ? `${ghostName} ${formatValue(item.ghost)}` : null,
          ].filter(Boolean);
          const selected = selectedKey === item.key;
          const body = (
            <>
              <span
                className={cn(
                  "truncate text-left",
                  item.muted ? "text-muted-foreground" : "text-foreground/85",
                )}
                title={item.label}
              >
                {item.label}
              </span>
              <span className="relative flex flex-col justify-center gap-0.5" aria-hidden>
                <span className={cn("relative block rounded-sm bg-muted", dense ? "h-1.5" : "h-3")}>
                  {finite(item.value) && !item.muted ? (
                    <span
                      data-slot="bar"
                      className="block h-full w-var rounded-sm swatch-var transition-width duration-300 ease-out motion-reduce:transition-none"
                      style={{ "--size": pct(item.value, scaleMax), "--swatch": color } as CSSProperties}
                    />
                  ) : null}
                </span>
                {hasCompare ? (
                  <span className="relative block h-1.5 rounded-sm bg-muted/60">
                    {finite(item.compareValue) && !item.muted ? (
                      <span
                        data-slot="compare-bar"
                        className="block h-full w-var rounded-sm swatch-var opacity-70 transition-width duration-300 ease-out motion-reduce:transition-none"
                        style={{ "--size": pct(item.compareValue, scaleMax), "--swatch": compareColor } as CSSProperties}
                      />
                    ) : null}
                  </span>
                ) : null}
                {finite(item.ghost) ? (
                  <span
                    data-slot="ghost"
                    className="absolute -top-0.5 -bottom-0.5 left-var w-0.5 -translate-x-1/2 rounded-full bg-foreground/35"
                    style={{ "--offset": pct(item.ghost, scaleMax) } as CSSProperties}
                  />
                ) : null}
              </span>
              <span
                className={cn(
                  "flex items-center justify-end gap-1.5 text-right feel-tabular",
                  item.muted && "text-muted-foreground",
                )}
              >
                <span className="whitespace-nowrap">{valueText}</span>
                {item.adornment}
              </span>
            </>
          );
          const rowClass = cn(
            "grid w-full items-center gap-3 rounded-md text-xs",
            grid,
            dense ? "py-0.5" : "px-1.5 py-1",
          );
          return (
            <li key={item.key}>
              {onSelect ? (
                <button
                  type="button"
                  onClick={() => onSelect(item.key)}
                  aria-label={`${parts.join(", ")}. Show examples`}
                  aria-pressed={selected}
                  className={cn(
                    rowClass,
                    "cursor-pointer outline-none transition-bg duration-150 hover:bg-muted/70 focus-visible:ring-2 focus-visible:ring-ring",
                    selected && "bg-muted",
                  )}
                >
                  {body}
                </button>
              ) : (
                <div className={rowClass} aria-label={parts.join(", ")} role="group">
                  {body}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {legend && (hasCompare || hasGhost) ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs text-muted-foreground" data-slot="bar-list-legend">
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="inline-block h-2 w-3 rounded-sm swatch-var" style={{ "--swatch": color } as CSSProperties} />
            {valueName ?? "Value"}
          </span>
          {hasCompare ? (
            <span className="inline-flex items-center gap-1.5">
              <span aria-hidden className="inline-block h-1.5 w-3 rounded-sm swatch-var opacity-70" style={{ "--swatch": compareColor } as CSSProperties} />
              {compareName}
            </span>
          ) : null}
          {hasGhost ? (
            <span className="inline-flex items-center gap-1.5">
              <span aria-hidden className="inline-block h-3 w-0.5 rounded-full bg-foreground/35" />
              {ghostName}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
