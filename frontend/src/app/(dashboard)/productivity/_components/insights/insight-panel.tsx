"use client";

import Link from "next/link";
import type { CSSProperties } from "react";
import { ArrowRight } from "lucide-react";

import { BarList, type BarListItem } from "@/components/charts/bar-list";
import { ShareBar, type ShareSeries } from "@/components/charts/share-bar";
import { DataLoadError } from "@/components/ui/data-load-error";
import { Skeleton } from "@/components/ui/skeleton";
import {
  INSIGHT_COMPARES,
  INSIGHT_LENSES,
  useProductivityInsights,
  type InsightCompare,
  type InsightPanelKey,
  type InsightResponse,
  type ProductivityWindow,
  type UserScope,
} from "@/lib/api/productivity";
import { cn } from "@/lib/utils";

import { MetricInfo } from "../metric-info";
import { Picker, Segmented } from "../picker";
import { InsightDrawer } from "./insight-drawer";
import {
  COMPARE_LABELS,
  CONFIRMED_HELP,
  CLARITY_SCOPE_HELP,
  ESTIMATED_HELP,
  MIN_N,
  PANEL_META,
  formatInsight,
  formatLift,
  lensMeta,
  seriesNames,
  type LensMeta,
} from "./insight-meta";
import { usePanelInsightState } from "./use-insight-state";

const SHARE_GREY = ["var(--chart-4)", "var(--chart-1)", "var(--chart-3)", "var(--chart-2)"];

interface Props {
  panel: InsightPanelKey;
  scope: UserScope;
  window: ProductivityWindow;
  /** Capability probe answered; gate fetches on it (fail closed). */
  ready: boolean;
  searchParams: URLSearchParams;
  /** Is the view about the caller only? Drives "your …" copy. */
  isSelf: boolean;
  /** Lenses offered (≤ 5); default: every lens for the panel. */
  lenses?: readonly string[];
  /** Home tab link (compact mode). Default: the panel's home tab. */
  href?: string;
  /** Query string appended to `href` (the shared filters). */
  hrefQuery?: string;
  /** Overview card: headline and the rows that explain it, no controls. */
  compact?: boolean;
  className?: string;
}

const COMPACT_ROWS = 3;
/** A bar this close to the scale reads as full. Compact mode hides those when a lower bar exists. */
const FULL_BAR = 99.5;

/** Compact cards show the gaps that explain a score, not a prefix of full bars. */
export function compactBarRows(data: InsightResponse): InsightResponse["rows"] {
  const scored = data.rows.filter((row) => typeof row.value === "number");
  const gaps = scored
    .filter((row) => (row.value as number) < FULL_BAR)
    .sort((a, b) => (a.value as number) - (b.value as number) || a.key.localeCompare(b.key));
  if (gaps.length > 0) return gaps.slice(0, COMPACT_ROWS);
  const headline = data.headline.value;
  if (typeof headline === "number" && headline < FULL_BAR) {
    return [
      {
        key: "headline",
        label: data.headline.label,
        value: headline,
        n: data.n,
        compare_value: null,
        team_median: null,
        lift: null,
        estimated: data.estimated,
      },
    ];
  }
  return scored.slice(0, COMPACT_ROWS);
}
/** Rows outside the preventable-rate population (no session; invalid or not acted on). */
const MUTED_ROWS = new Set(["not_linked", "noise"]);

/**
 * The one presentation pattern for project 033 insights:
 *
 *   question → headline + takeaway → chart → drawer of examples
 *
 * The Lens control swaps the dataset under the same layout; Compare adds
 * a team-median tick or a second series. State lives in the URL.
 */
export function InsightPanel({
  panel,
  scope,
  window: win,
  ready,
  searchParams,
  isSelf,
  lenses,
  href,
  hrefQuery,
  compact = false,
  className,
}: Props) {
  const meta = PANEL_META[panel];
  const lensOptions = (lenses ?? INSIGHT_LENSES[panel]).slice(0, 5);
  const st = usePanelInsightState(panel, searchParams);
  const lens = compact ? lensOptions[0] : lensOptions.includes(st.lens) ? st.lens : lensOptions[0];
  const compare: InsightCompare = compact ? "none" : st.compare;
  const { data: raw, error, mutate } = useProductivityInsights(
    scope,
    { panel, lens, compare, ...win },
    ready,
  );
  const lm = lensMeta(panel, lens);
  const question = isSelf ? meta.question : meta.questionOthers;
  // Only ever render a response for the query on screen: a response for a
  // different panel / lens / compare (e.g. kept while the next one loads)
  // would be relabelled as the new lens. The hook drops previous data on a
  // key change (scope / window); this guards the response's own identity.
  const data = matchesQuery(raw, panel, lens, compare) ? raw : undefined;
  const loading = !ready || !data;
  const selectedRow = data?.rows.find((r) => r.key === st.selectedKey);

  const controls = compact ? null : (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2" data-testid="insight-controls">
      {/* Phones get a dropdown: three long lens names do not fit in a row. */}
      <div className="sm:hidden">
        <Picker
          label="Lens"
          value={lens}
          options={lensOptions}
          optionLabel={(l) => lensMeta(panel, l).label}
          onChange={st.setLens}
        />
      </div>
      <div className="hidden sm:block">
        <Segmented
          label="Lens"
          value={lens}
          options={lensOptions}
          optionLabel={(l) => lensMeta(panel, l).label}
          onChange={st.setLens}
        />
      </div>
      <Picker
        label="Compare"
        value={compare}
        options={INSIGHT_COMPARES}
        optionLabel={(c) => COMPARE_LABELS[c]}
        onChange={st.setCompare}
      />
    </div>
  );

  let body;
  if (error) {
    body = <DataLoadError what="this insight" onRetry={() => void mutate()} detail={statusOf(error)} />;
  } else if (loading || !data) {
    body = compact ? (
      <p className="text-body-sm text-foreground/80">Checking this window.</p>
    ) : (
      <Skeleton data-testid="panel-skeleton" className="h-56 w-full" />
    );
  } else if (!data.enough_data || data.n < MIN_N) {
    body = <NotEnoughData n={data.n} noun={meta.unitNoun} />;
  } else {
    body = (
      <div className="flex min-w-0 flex-col gap-4" data-testid="insight-body">
        <Headline data={data} compare={compare} compact={compact} />
        <div data-testid="insight-chart" className="min-w-0">
          <InsightChart
            data={data}
            lens={lens}
            lm={lm}
            compare={compare}
            compact={compact}
            selectedKey={st.selectedKey}
            onSelect={compact ? undefined : (k) => st.select(k)}
          />
          {compact ? null : <p className="mt-2 text-xs text-muted-foreground [text-wrap:pretty]">{lm.hint}</p>}
        </div>
      </div>
    );
  }

  const link = href ?? meta.href;
  return (
    <section
      aria-label={question}
      data-testid={`insight-${panel}`}
      data-lens={lens}
      className={cn("flex min-w-0 flex-col gap-3 rounded-2xl border border-foreground/70 bg-card p-4", className)}
    >
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-col gap-1">
          {compact ? (
            <p className="text-xs font-medium uppercase tracking-wide text-foreground">{meta.name}</p>
          ) : null}
          <h2 className={cn("font-semibold [text-wrap:balance]", compact ? "text-sm" : "text-base")}>{question}</h2>
          {data && !error ? <SampleBadges data={data} noun={meta.unitNoun} /> : null}
        </div>
        {controls}
      </div>

      {body}

      {compact ? (
        <Link
          href={hrefQuery ? `${link}?${hrefQuery}` : link}
          className="inline-flex h-11 items-center gap-1 self-start rounded-md border border-foreground/70 bg-background px-3 text-sm font-medium text-foreground md:h-8"
        >
          See details in {meta.homeTab}
          <ArrowRight aria-hidden className="size-4" />
        </Link>
      ) : (
        <InsightDrawer
          panel={panel}
          lens={lens}
          selectedKey={st.selectedKey}
          keyLabel={selectedRow?.label}
          scope={scope}
          window={win}
          enabled={ready}
          onClose={() => st.select(undefined)}
        />
      )}
    </section>
  );
}

function SampleBadges({ data, noun }: { data: InsightResponse; noun: [string, string] }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-2xs text-muted-foreground">
      <span
        data-testid="insight-kind"
        className={cn(
          "inline-flex items-center rounded-full border px-2 py-0.5",
          data.estimated
            ? "border-surface-info-border bg-surface-info text-surface-info-foreground"
            : "border-surface-success-border bg-surface-success text-surface-success-foreground",
        )}
      >
        <MetricInfo
          label={data.estimated ? "Estimated" : "Confirmed"}
          description={
            data.estimated
              ? data.panel === "clarity"
                ? `${ESTIMATED_HELP} ${CLARITY_SCOPE_HELP}`
                : ESTIMATED_HELP
              : CONFIRMED_HELP
          }
        />
      </span>
      <span data-testid="insight-n" className="feel-tabular">
        n = {data.n.toLocaleString()} {data.n === 1 ? noun[0] : noun[1]}
      </span>
    </div>
  );
}

function Headline({ data, compare, compact }: { data: InsightResponse; compare: InsightCompare; compact: boolean }) {
  const h = data.headline;
  const showTeam = !compact && compare === "team" && h.team_median !== null;
  const figure = (
    <span
      className={cn("feel-tabular font-heading leading-none", compact ? "text-h3" : "text-h1")}
    >
      {formatInsight(h.value, h.unit)}
    </span>
  );
  const label = (
    <span className={cn(compact ? "text-caption text-muted-foreground" : "text-sm text-muted-foreground")}>
      {h.label}
    </span>
  );
  return (
    <div className="flex min-w-0 flex-col gap-1" data-testid="insight-headline">
      {compact ? (
        <div className="flex flex-col gap-1">
          {label}
          {figure}
        </div>
      ) : (
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {figure}
          {label}
          {showTeam ? (
            <span className="text-xs text-muted-foreground/80" data-testid="headline-team">
              Team median {formatInsight(h.team_median, h.unit)}
            </span>
          ) : null}
        </div>
      )}
      {!compact && data.takeaway ? (
        <p data-testid="insight-takeaway" className="text-sm text-foreground/85 [text-wrap:pretty]">
          {data.takeaway}
        </p>
      ) : null}
    </div>
  );
}

interface ChartProps {
  data: InsightResponse;
  lens: string;
  lm: LensMeta;
  compare: InsightCompare;
  compact: boolean;
  selectedKey: string | undefined;
  onSelect?: (key: string) => void;
}

function InsightChart({ data, lens, lm, compare, compact, selectedKey, onSelect }: ChartProps) {
  const names = seriesNames(compare);
  if (lm.chart === "share") {
    const values = (pick: (r: InsightResponse["rows"][number]) => number | null) =>
      Object.fromEntries(data.rows.map((r) => [r.key, pick(r)]));
    // "By clarity" is itself a thirds comparison: both series always show.
    const shareRows =
      compact && data.rows.some((r) => (r.value ?? 0) > 0)
        ? data.rows.filter((r) => (r.value ?? 0) > 0)
        : data.rows;
    const series: ShareSeries[] =
      lens === "by_clarity"
        ? [
            { name: "Clearest third", values: values((r) => r.value) },
            { name: "Least clear third", values: values((r) => r.compare_value) },
          ]
        : [{ name: names.value, values: values((r) => r.value) }];
    if (lens !== "by_clarity" && compare === "thirds") {
      series.push({ name: names.compare, values: values((r) => r.compare_value) });
    }
    if (compare === "team") {
      const team = values((r) => r.team_median ?? (lens === "by_clarity" ? null : r.compare_value));
      if (Object.values(team).some((v) => v !== null)) series.push({ name: "Team median", values: team, reference: true });
    }
    return (
      <ShareBar
        data-testid="insight-share"
        label={lm.label}
        dense={compact}
        segments={shareRows.map((r) => ({ key: r.key, label: r.label, muted: MUTED_ROWS.has(r.key) }))}
        series={series}
        onSelect={onSelect}
        selectedKey={selectedKey}
        colorFor={(index, segment) =>
          segment.muted ? "var(--muted-foreground)" : SHARE_GREY[index % SHARE_GREY.length]
        }
      />
    );
  }

  const rows = compact ? compactBarRows(data) : data.rows;
  const meter = rows.length === 1 && rows[0]?.key === "headline" ? rows[0].value : null;
  if (typeof meter === "number") {
    const width = Math.max(0, Math.min(100, meter));
    return (
      <div data-testid="insight-bars" aria-hidden className="flex h-8 items-center">
        <span className="relative block h-1.5 w-full rounded-sm bg-muted">
          <span
            data-slot="bar"
            className="block h-full w-var rounded-sm swatch-var"
            style={{ "--size": `${width}%`, "--swatch": "var(--chart-2)" } as CSSProperties}
          />
        </span>
      </div>
    );
  }
  const items: BarListItem[] = rows.map((r) => {
    const thin = r.n < MIN_N;
    const lift = lens === "impact" ? formatLift(r.lift) : null;
    return {
      key: r.key,
      label: r.label,
      value: r.value,
      compareValue: compare === "thirds" && !thin ? r.compare_value : null,
      ghost: compare === "team" && !thin ? (r.team_median ?? r.compare_value) : null,
      muted: thin || MUTED_ROWS.has(r.key),
      note: thin ? "Not enough data" : undefined,
      adornment:
        lift && !thin ? (
          <span
            className="rounded-full border px-1.5 text-3xs text-muted-foreground"
            title="Satisfied rate when most prompts meet this, divided by when they don't"
          >
            {lift}
          </span>
        ) : undefined,
    };
  });
  return (
    <BarList
      data-testid="insight-bars"
      label={lm.label}
      items={items}
      max={lm.unit === "pct" ? 100 : undefined}
      formatValue={(v) => formatInsight(v, lm.unit)}
      onSelect={onSelect}
      selectedKey={selectedKey}
      valueName={names.value}
      compareName={names.compare}
      ghostName="Team median"
      color="var(--chart-2)"
      dense={compact}
      legend={!compact}
    />
  );
}

function NotEnoughData({ n, noun }: { n: number; noun: [string, string] }) {
  return (
    <p
      data-testid="insight-not-enough"
      className="text-pretty text-body-sm text-muted-foreground"
    >
      Results appear once there are at least {MIN_N} {noun[1]} in this window
      {n > 0 ? ` (${n} so far)` : ""}. Try a longer date range.
    </p>
  );
}

/** Does this response belong to the (panel, lens, compare) being shown? */
export function matchesQuery(
  data: InsightResponse | undefined,
  panel: InsightPanelKey,
  lens: string,
  compare: InsightCompare,
): data is InsightResponse {
  return !!data && data.panel === panel && data.lens === lens && data.compare === compare;
}

function statusOf(error: Error): string | undefined {
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" ? `HTTP ${status}` : undefined;
}
