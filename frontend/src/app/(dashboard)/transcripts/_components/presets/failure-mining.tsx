"use client";

/**
 * Preset 3: Failure mining.
 *
 * "Where are agents getting stuck, denied, or looping?"
 *
 * Hour-bucketed bar chart of failure metrics (hook_blocks,
 * hook_non_blocking_errors, tool_denials, interruptions, tool_errors), a
 * top error patterns table, and a day-of-week-by-hour heatmap. The Sankey
 * transitions heat-map is a Phase 6 stretch, deferred per Phase 5.5 sign-off.
 */

import { AlertOctagon, AlertTriangle, Slash, ShieldOff, Zap } from "lucide-react";
import { useMemo } from "react";

import {
  scopeParam,
  selectFromBatch,
  useCanReadOrg,
  useTelemetryAggBatch,
  type AggResponse,
  type BatchAggQuery,
  type FailuresDimensions,
  type FailuresMetrics,
} from "@/lib/api/telemetry-agg";
import { dimensionToGroupBy } from "@/lib/composer";

import { ChartEmptyState } from "@/components/charts/chart-empty-state";
import {
  ERROR_COLOR,
  formatMetricLabel,
  pivotAggToChart,
} from "@/components/charts/chart-shared";
import { Heatmap } from "@/components/charts/heatmap";
import { StackedBarChart } from "@/components/charts/stacked-bar";
import { TruncationNotice } from "@/components/charts/truncation-notice";
import {
  bucketParam,
  ScopeChip,
  windowToParams,
  type PresetProps,
} from "./preset-shared";

const FAILURE_METRIC_LABELS: Record<keyof FailuresMetrics, string> = {
  tool_errors: "Tool errors",
  tool_denials: "Tool denials",
  hook_blocks: "Hook blocks",
  hook_non_blocking_errors: "Hook warnings (non-blocking)",
  interruptions: "Interruptions",
};

const FAILURE_ICONS = {
  tool_errors: AlertOctagon,
  tool_denials: ShieldOff,
  hook_blocks: Slash,
  hook_non_blocking_errors: AlertTriangle,
  interruptions: Zap,
} as const;

export function FailureMiningPreset({ state }: PresetProps) {
  const window = windowToParams(state.window);
  const groupBy = dimensionToGroupBy(state.dimension);
  // Same scope contract as every other preset: `user_id` alone no
  // longer means "whatever the server feels like" — it is read against
  // `scope`, and a foreign id under the default `self` is a 403. An
  // admin gets the org rollup this preset's framing implies; everyone
  // else gets their own rows, said out loud in the header.
  const canReadOrg = useCanReadOrg();
  const filterUser = state.filters.user;
  const scope = filterUser ? "user" : canReadOrg ? "org" : "self";

  // NEURA-655: even with one primitive, routing through the batch hook
  // keeps every preset on the same data path. Slot 0 = failures.
  const batchQueries = useMemo<BatchAggQuery[]>(
    () => [
      {
        primitive: "failures",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          ...scopeParam(scope),
          user_id: filterUser,
          repo_name: state.filters.repo,
          group_by: groupBy,
        },
      },
    ],
    [state, window, groupBy, scope, filterUser],
  );
  const batch = useTelemetryAggBatch(batchQueries);
  const failuresData = selectFromBatch<AggResponse<FailuresDimensions, FailuresMetrics>>(
    batch.data,
    0,
  );
  const failuresError = batch.data?.responses[0]?.error ?? null;

  const stackedChart = useMemo(
    () =>
      pivotAggToChart(
        failuresData ?? undefined,
        [
          "tool_errors",
          "tool_denials",
          "hook_blocks",
          "hook_non_blocking_errors",
          "interruptions",
        ],
        () => "All",
        (_d, metric) =>
          FAILURE_METRIC_LABELS[metric as keyof FailuresMetrics] ?? metric ?? "",
      ),
    [failuresData],
  );

  // Sum metrics per kind for the "top error patterns" panel.
  const metricTotals = useMemo(() => {
    const t: Record<keyof FailuresMetrics, number> = {
      tool_errors: 0,
      tool_denials: 0,
      hook_blocks: 0,
      hook_non_blocking_errors: 0,
      interruptions: 0,
    };
    for (const row of failuresData?.rows ?? []) {
      for (const k of Object.keys(t) as (keyof FailuresMetrics)[]) {
        t[k] += (row.metrics as Record<string, number>)[k] ?? 0;
      }
    }
    return t;
  }, [failuresData]);

  const sortedTotals = useMemo(
    () =>
      (Object.keys(metricTotals) as (keyof FailuresMetrics)[]).sort(
        (a, b) => metricTotals[b] - metricTotals[a],
      ),
    [metricTotals],
  );

  if (batch.isLoading && !batch.data) return <ChartEmptyState variant="loading" />;
  if (batch.error)
    return (
      <ChartEmptyState
        variant="error"
        message={
          batch.error.status === 503
            ? "Telemetry isn't wired in this environment yet."
            : `Couldn't load failures: ${batch.error.message}`
        }
      />
    );
  if (failuresError)
    return (
      <ChartEmptyState
        variant="error"
        message={`Couldn't load failures: ${failuresError.message}`}
      />
    );

  const totalFailures = sortedTotals.reduce(
    (acc, k) => acc + metricTotals[k],
    0,
  );

  return (
    <div className="space-y-8">
      <TruncationNotice truncated={failuresData?.truncated} />
      <section>
        <header className="mb-2 flex items-baseline justify-between gap-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Failures per {state.bucket}
            {canReadOrg || filterUser ? null : <ScopeChip />}
          </h3>
          <span
            className="text-xs text-muted-foreground"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {formatMetricLabel(totalFailures)} total · {failuresData?.total_buckets ?? 0} buckets
          </span>
        </header>
        <StackedBarChart data={stackedChart} bucket={state.bucket} />
      </section>

      <section>
        <header className="mb-3">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Top error patterns
          </h3>
          <p className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]">
            Sorted by frequency in the current window
          </p>
        </header>
        <ul className="divide-y rounded-lg border">
          {sortedTotals.map((k) => {
            const Icon = FAILURE_ICONS[k as keyof typeof FAILURE_ICONS];
            const value = metricTotals[k];
            const pct = totalFailures === 0 ? 0 : (value / totalFailures) * 100;
            return (
              <li
                key={k}
                className="grid grid-cols-[auto_1fr_auto_auto] items-center gap-3 px-3 py-2 text-sm"
              >
                <span
                  aria-hidden
                  className="inline-flex size-7 items-center justify-center rounded-md"
                  style={{
                    backgroundColor:
                      k === "tool_errors"
                        ? `color-mix(in oklch, ${ERROR_COLOR} 18%, transparent)`
                        : "color-mix(in oklch, var(--muted) 80%, transparent)",
                    color:
                      k === "tool_errors" ? ERROR_COLOR : "var(--foreground)",
                  }}
                >
                  <Icon className="size-3.5" />
                </span>
                <span className="font-medium text-foreground/90">
                  {FAILURE_METRIC_LABELS[k]}
                </span>
                <span
                  className="text-foreground"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {formatMetricLabel(value)}
                </span>
                <span
                  className="text-xs text-muted-foreground"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {pct.toFixed(0)}%
                </span>
              </li>
            );
          })}
        </ul>
      </section>

      <section>
        <header className="mb-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Hour-of-week heatmap
          </h3>
          <p className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]">
            All-failure density by day of week × hour. Best read on
            7d+ windows.
          </p>
        </header>
        <Heatmap
          data={failuresData ?? undefined}
          metricKeys={[
            "tool_errors",
            "tool_denials",
            "hook_blocks",
            "hook_non_blocking_errors",
            "interruptions",
          ]}
        />
      </section>
    </div>
  );
}
