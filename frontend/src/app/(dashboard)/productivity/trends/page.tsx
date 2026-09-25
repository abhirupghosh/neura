"use client";

import { Suspense, useCallback, useMemo, useState } from "react";
import { Check, Save, Share2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useProductivityMetrics,
  useProductivityTimeseries,
} from "@/lib/api/productivity";
import {
  CHART_TYPES,
  CHART_TYPE_LABELS,
  DEFAULT_VIEWS,
  ROLLING_WINDOWS,
  addSavedView,
  loadSavedViews,
  parseTrends,
  persistSavedViews,
  removeSavedView,
  type TrendsState,
  type TrendsView,
} from "@/lib/productivity-filters";
import { INSIGHT_TREND_METRICS, describe, humanize } from "@/lib/productivity-metrics";

import { timeseriesToChart } from "../_components/chart-data";
import { MetricPicker } from "../_components/metric-picker";
import { Panel } from "../_components/panel";
import { Segmented } from "../_components/picker";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";
import { TrendChart } from "../_components/trend-chart";
import { ViewsRail } from "../_components/views-rail";

export default function ProductivityTrendsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell show={{ grain: true }}>{(ctx) => <Trends ctx={ctx} />}</ProductivityShell>
    </Suspense>
  );
}

function sameView(v: TrendsView, trends: TrendsState, grain: string): boolean {
  return (
    v.grain === grain &&
    v.trends.chart === trends.chart &&
    v.trends.rolling === trends.rolling &&
    v.trends.orgTotal === trends.orgTotal &&
    v.trends.metrics.join(",") === trends.metrics.join(",")
  );
}

function Trends({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, colorFor, searchParams, setFilters, canViewOthers } = ctx;
  const trends = useMemo(() => parseTrends(searchParams), [searchParams]);
  const { data: catalogueData } = useProductivityMetrics();
  const catalogue = catalogueData?.metrics;

  const multiPerson =
    filters.people.kind === "all" ||
    (filters.people.kind === "users" && filters.people.ids.length > 1);
  const orgTotal = canViewOthers && multiPerson && trends.orgTotal;

  const { data, error, isLoading, mutate } = useProductivityTimeseries(
    filters.people,
    { ...win, metrics: trends.metrics, grain: filters.grain, group: orgTotal ? "all" : "user" },
    ready,
  );

  const [saved, setSaved] = useState<TrendsView[]>(() =>
    typeof window === "undefined" ? [] : loadSavedViews(globalThis.localStorage),
  );
  const [copied, setCopied] = useState(false);

  const writeTrends = useCallback(
    (patch: Partial<TrendsState>, grain = filters.grain) =>
      setFilters({ grain }, { ...trends, ...patch }),
    [setFilters, trends, filters.grain],
  );

  const onSave = useCallback(() => {
    const name = globalThis.prompt?.("Name this view:")?.trim();
    if (!name) return;
    const next = addSavedView(saved, name, trends, filters.grain);
    setSaved(next);
    persistSavedViews(globalThis.localStorage, next);
  }, [saved, trends, filters.grain]);

  const onDelete = useCallback(
    (id: string) => {
      const next = removeSavedView(saved, id);
      setSaved(next);
      persistSavedViews(globalThis.localStorage, next);
    },
    [saved],
  );

  const onCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(globalThis.location.href);
      setCopied(true);
      globalThis.setTimeout(() => setCopied(false), 1400);
    } catch {
      /* clipboard unavailable; the URL is still in the address bar */
    }
  }, []);

  const activeId = [...DEFAULT_VIEWS, ...saved].find((v) => sameView(v, trends, filters.grain))?.id;
  const labelOf = (key: string) =>
    catalogue?.find((m) => m.key === key)?.label ?? INSIGHT_TREND_METRICS[key]?.label ?? humanize(key);

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4 lg:grid-cols-[minmax(0,200px)_minmax(0,1fr)]">
      <ViewsRail
        defaults={DEFAULT_VIEWS}
        saved={saved}
        activeId={activeId}
        onLoad={(v) => writeTrends(v.trends, v.grain)}
        onDelete={onDelete}
      />

      <div className="flex min-w-0 flex-col gap-4">
        <div
          role="group"
          aria-label="Chart builder"
          className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-2xl border bg-card/50 p-3 sm:p-4"
        >
          {catalogue ? (
            <MetricPicker
              value={trends.metrics}
              catalogue={catalogue}
              onChange={(metrics) => writeTrends({ metrics })}
            />
          ) : null}
          <Segmented
            label="Chart"
            value={trends.chart}
            options={CHART_TYPES}
            optionLabel={(c) => CHART_TYPE_LABELS[c]}
            onChange={(chart) => writeTrends({ chart })}
          />
          <Segmented
            label="Rolling avg"
            value={String(trends.rolling)}
            options={ROLLING_WINDOWS.map(String)}
            optionLabel={(r) => (r === "0" ? "Off" : `${r} pts`)}
            onChange={(r) => writeTrends({ rolling: Number(r) as TrendsState["rolling"] })}
          />
          {canViewOthers && multiPerson ? (
            <Segmented
              label="Series"
              value={trends.orgTotal ? "org" : "people"}
              options={["people", "org"] as const}
              optionLabel={(v) => (v === "org" ? "Org total" : "Per person")}
              onChange={(v) => writeTrends({ orgTotal: v === "org" })}
            />
          ) : null}
          <div className="ml-auto flex gap-2">
            <Button variant="outline" size="sm" onClick={onSave}>
              <Save aria-hidden className="size-3.5" /> Save view
            </Button>
            <Button variant="outline" size="sm" onClick={() => void onCopy()}>
              {copied ? <Check aria-hidden className="size-3.5" /> : <Share2 aria-hidden className="size-3.5" />}
              {copied ? "Copied" : "Copy link"}
            </Button>
          </div>
        </div>

        {trends.metrics.map((metric) => {
          const chart = timeseriesToChart(data, metric, labelFor, trends.rolling, colorFor);
          const def = catalogue?.find((m) => m.key === metric);
          const unit = def?.unit ?? INSIGHT_TREND_METRICS[metric]?.unit;
          return (
            <Panel
              key={metric}
              title={panelTitle(labelOf(metric), unit)}
              description={describe(metric, catalogue)}
              loading={!ready || (isLoading && !data)}
              error={error ?? null}
              what="the time series"
              onRetry={() => void mutate()}
              empty={!!data && chart.xLabels.length === 0}
            >
              <TrendChart
                type={trends.chart}
                data={chart}
                grain={filters.grain}
                hideTotals={trends.rolling > 1 || (def ? def.aggregation !== "sum" : false)}
              />
            </Panel>
          );
        })}
      </div>
    </div>
  );
}

/**
 * "Engaged hours", not "Engaged hours (hours)": the unit is appended only
 * when it adds something — never for plain counts or ratios, and never
 * when the label already names it.
 */
function panelTitle(label: string, unit: string | undefined): string {
  if (!unit || unit === "count" || unit === "ratio" || unit === "score") return label;
  if (unit === "pct" || unit === "percent") {
    // "Satisfied rate" and "Preventable share" already say they are shares.
    return /%|rate|share|percent/i.test(label) ? label : `${label} (%)`;
  }
  return label.toLowerCase().includes(unit.toLowerCase()) ? label : `${label} (${unit})`;
}
