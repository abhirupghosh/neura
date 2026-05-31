"use client";

/**
 * Preset 2: Team productivity / adoption.
 *
 * "Is the org actually using agents, and how heavily?"
 *
 * Three stacked sections:
 *   1. Sessions per day line chart (the headline curve).
 *   2. Parallelism overlay — peak concurrent sessions per user-day,
 *      surfaced as a top-N list with the longest overlap minutes.
 *   3. Token consumption area chart (input + output + cache split).
 *
 * The wireframe spec calls these out as distinct visual zones rather
 * than overlaying everything on one chart — the metrics have very
 * different scales (1-10 sessions vs millions of tokens) and the
 * legend would be impossible to parse.
 */

import { useMemo } from "react";

import {
  useTelemetryAggSessions,
  useTelemetryAggTokens,
  useTelemetryParallelism,
} from "@/lib/api/telemetry-agg";
import { dimensionToGroupBy } from "@/lib/composer";

import { AreaChart } from "../charts/area";
import { ChartEmptyState } from "../charts/chart-empty-state";
import {
  formatMetricLabel,
  pivotAggToChart,
} from "../charts/chart-shared";
import { LineChart } from "../charts/line";
import { bucketParam, windowToParams, type PresetProps } from "./preset-shared";

export function TeamProductivityPreset({ state }: PresetProps) {
  const window = windowToParams(state.window);
  const groupBy = dimensionToGroupBy(state.dimension);

  const sessions = useTelemetryAggSessions({
    bucket: bucketParam(state),
    from: window.from,
    to: window.to,
    user_id: state.filters.user,
    repo_name: state.filters.repo,
    group_by: groupBy,
  });
  const tokens = useTelemetryAggTokens({
    bucket: bucketParam(state),
    from: window.from,
    to: window.to,
    user_id: state.filters.user,
    repo_name: state.filters.repo,
    group_by: "none",
  });
  const parallelism = useTelemetryParallelism({
    user_id: state.filters.user,
    from: window.from,
    to: window.to,
    limit: 50,
  });

  const sessionsChart = useMemo(
    () =>
      pivotAggToChart(
        sessions.data,
        ["sessions"],
        (d) =>
          state.dimension === "user"
            ? `${(d.user_id as string)?.slice(0, 8) ?? "user"}…`
            : "Sessions",
      ),
    [sessions.data, state.dimension],
  );

  const tokensChart = useMemo(() => {
    if (!tokens.data) return { xLabels: [], series: [] };
    // Tokens is a single dimension (model) but with four metrics —
    // we render each metric as its own series for the area stack.
    const datum = pivotAggToChart(
      tokens.data,
      [
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_create_tokens",
      ],
      () => "all-models",
      (_d, metric) => {
        switch (metric) {
          case "input_tokens":
            return "Input";
          case "output_tokens":
            return "Output";
          case "cache_read_tokens":
            return "Cache read";
          case "cache_create_tokens":
            return "Cache create";
          default:
            return metric ?? "";
        }
      },
    );
    return datum;
  }, [tokens.data]);

  const topParallelDays = useMemo(() => {
    const rows = parallelism.data?.rows ?? [];
    return [...rows]
      .sort(
        (a, b) =>
          b.peak_concurrent_sessions - a.peak_concurrent_sessions ||
          b.total_overlap_minutes - a.total_overlap_minutes,
      )
      .slice(0, 6);
  }, [parallelism.data]);

  if (sessions.isLoading && !sessions.data) return <ChartEmptyState variant="loading" />;
  if (sessions.error)
    return (
      <ChartEmptyState
        variant="error"
        message={
          sessions.error.status === 503
            ? "Telemetry isn't wired in this environment yet."
            : `Couldn't load sessions: ${sessions.error.message}`
        }
      />
    );

  return (
    <div className="space-y-8">
      <section>
        <header className="mb-2 flex items-baseline justify-between gap-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Active sessions per {state.bucket}
          </h3>
          <span
            className="text-xs text-muted-foreground"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {sessions.data?.total_buckets ?? 0} buckets
          </span>
        </header>
        <LineChart data={sessionsChart} bucket={state.bucket} />
      </section>

      <section>
        <header className="mb-3">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Peak concurrent sessions per user-day
          </h3>
          <p
            className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            Top {topParallelDays.length} parallel days · how many tools
            ran in flight at once
          </p>
        </header>
        {parallelism.error ? (
          <ChartEmptyState
            variant="error"
            message={
              parallelism.error.status === 503
                ? "Parallelism data not yet wired in this environment."
                : `Couldn't load parallelism: ${parallelism.error.message}`
            }
          />
        ) : topParallelDays.length === 0 ? (
          <ChartEmptyState variant="empty" message="No parallel days recorded yet." />
        ) : (
          <ul role="list" className="divide-y rounded-lg border">
            {topParallelDays.map((row) => (
              <li
                key={`${row.user_id}-${row.day}`}
                className="grid grid-cols-[1fr_auto_auto_auto] items-baseline gap-4 px-3 py-2 text-sm"
              >
                <span
                  className="truncate font-medium text-foreground/90"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {row.user_id.slice(0, 8)}…
                </span>
                <span
                  className="text-muted-foreground"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {row.day}
                </span>
                <span
                  className="text-foreground"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  peak {row.peak_concurrent_sessions}
                </span>
                <span
                  className="text-muted-foreground"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {formatMetricLabel(row.total_overlap_minutes)} min
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <header className="mb-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Token consumption
          </h3>
          <p className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]">
            Input / output / cache split across the team
          </p>
        </header>
        {tokens.isLoading && !tokens.data ? (
          <ChartEmptyState variant="loading" />
        ) : tokens.error ? (
          <ChartEmptyState
            variant="error"
            message={`Couldn't load tokens: ${tokens.error.message}`}
          />
        ) : (
          <AreaChart data={tokensChart} bucket={state.bucket} height={200} />
        )}
      </section>
    </div>
  );
}
