"use client";

import { Suspense, useMemo } from "react";

import { Heatmap } from "@/components/charts/heatmap";
import { LineChart } from "@/components/charts/line";
import { StackedBarChart } from "@/components/charts/stacked-bar";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useProductivityBreakdown,
  useProductivityMetrics,
  useProductivitySummary,
  useProductivityTimeseries,
} from "@/lib/api/productivity";

import {
  axisBucket,
  breakdownToChart,
  lengthBucketLabel,
  metricsAsSeries,
  sumBreakdown,
  weekdayHourGrid,
} from "../_components/chart-data";
import { Panel } from "../_components/panel";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";
import { SummaryStrip } from "../_components/summary-strip";

export default function ProductivityPatternsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell show={{ grain: true }}>{(ctx) => <Patterns ctx={ctx} />}</ProductivityShell>
    </Suspense>
  );
}

const TIMING_KEYS = [
  "agent_run_per_prompt_median_min",
  "agent_run_per_prompt_p90_min",
  "human_wait_median_min",
  "human_wait_p75_min",
] as const;

const TIMING_SERIES = [
  { key: "agent_run_minutes_after_prompts", label: "Agent run" },
  { key: "human_wait_minutes", label: "Human wait" },
];

const PARALLEL_SERIES = [
  { key: "peak_concurrent_steered", label: "Peak concurrent steered sessions" },
];

const PARALLEL_MINUTES = [{ key: "parallel_minutes_2plus", label: "Minutes with 2+ steered sessions" }];

/** Clay hue (DESIGN.md brand anchor) for the activity heatmap ramp. */
const CLAY_HUE = 45;

function Patterns({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor } = ctx;
  const scope = filters.people;
  const { data: catalogue } = useProductivityMetrics();

  const heat = useProductivityBreakdown(scope, { dim: "weekday_hour", ...win }, ready);
  const lengths = useProductivityBreakdown(scope, { dim: "length_bucket", ...win }, ready);
  const summary = useProductivitySummary(scope, win, ready);
  const timing = useProductivityTimeseries(
    scope,
    { ...win, grain: filters.grain, metrics: TIMING_SERIES.map((s) => s.key), group: "all" },
    ready,
  );
  const parallel = useProductivityTimeseries(
    scope,
    {
      ...win,
      grain: filters.grain,
      metrics: ["peak_concurrent_steered", "parallel_minutes_2plus"],
      group: "all",
    },
    ready,
  );

  const grid = useMemo(() => weekdayHourGrid(heat.data?.rows, "prompts"), [heat.data]);
  const gridEmpty = grid.every((row) => row.every((v) => v === 0));
  const lengthChart = useMemo(() => {
    const chart = breakdownToChart(sumBreakdown(lengths.data?.rows), [
      { key: "prompts", label: "Prompts" },
    ]);
    return { ...chart, xLabels: chart.xLabels.map(lengthBucketLabel) };
  }, [lengths.data]);
  const timingChart = useMemo(() => metricsAsSeries(timing.data, TIMING_SERIES), [timing.data]);
  const peakChart = useMemo(() => metricsAsSeries(parallel.data, PARALLEL_SERIES), [parallel.data]);
  const minutesChart = useMemo(() => metricsAsSeries(parallel.data, PARALLEL_MINUTES), [parallel.data]);
  const loading = (r: { data?: unknown; isLoading: boolean }) => !ready || (r.isLoading && !r.data);

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-2">
      <Panel
        title="When prompts happen"
        description={`Human prompts by weekday and hour (${filters.tz}). Darker is busier; the darkest cell is ${Math.max(0, ...grid.flat()).toLocaleString()} prompts.`}
        className="xl:col-span-2"
        loading={loading(heat)}
        error={heat.error ?? null}
        onRetry={() => void heat.mutate()}
        empty={!!heat.data && gridEmpty}
      >
        <Heatmap data={undefined} metricKeys={[]} grid={grid} hue={CLAY_HUE} />
      </Panel>

      <Panel
        title="Prompt length"
        description="Human prompts per length bucket, in characters (system reminders stripped)."
        loading={loading(lengths)}
        error={lengths.error ?? null}
        onRetry={() => void lengths.mutate()}
        empty={!!lengths.data && lengthChart.xLabels.length === 0}
      >
        <StackedBarChart data={lengthChart} bucket="day" height={240} hideTotals />
      </Panel>

      <Panel
        title="Agent run vs human wait"
        description="Minutes the agent ran after prompts, and minutes before the next prompt."
        loading={loading(timing)}
        error={timing.error ?? null}
        onRetry={() => void timing.mutate()}
        empty={!!timing.data && timingChart.xLabels.length === 0}
      >
        <LineChart
          data={timingChart}
          bucket={axisBucket(filters.grain, timingChart.xLabels.length)}
          height={240}
        />
      </Panel>

      <SummaryStrip
        title="Run and wait times"
        keys={TIMING_KEYS}
        data={summary.data}
        error={summary.error}
        loading={!ready || summary.isLoading}
        onRetry={() => void summary.mutate()}
        labelFor={labelFor}
        catalogue={catalogue?.metrics}
      />

      <Panel
        title="Parallelism"
        description="Peak steered sessions active in the same minute."
        loading={loading(parallel)}
        error={parallel.error ?? null}
        onRetry={() => void parallel.mutate()}
        empty={!!parallel.data && peakChart.xLabels.length === 0}
      >
        <LineChart
          data={peakChart}
          bucket={axisBucket(filters.grain, peakChart.xLabels.length)}
          height={200}
          hideTotals
        />
      </Panel>

      <Panel
        title="Parallel minutes"
        description="Minutes with two or more steered sessions active."
        loading={loading(parallel)}
        error={parallel.error ?? null}
        onRetry={() => void parallel.mutate()}
        empty={!!parallel.data && minutesChart.xLabels.length === 0}
      >
        <StackedBarChart
          data={minutesChart}
          bucket={axisBucket(filters.grain, minutesChart.xLabels.length)}
          height={200}
        />
      </Panel>
    </div>
  );
}
