"use client";

/**
 * Preset 4: Per-engineer coaching.
 *
 * "What is each engineer's pattern, what should they try?"
 *
 * Per-user trend with a dashed org-P50 ghost overlay so a developer
 * can see "am I above or below median?". The ghost line is computed
 * client-side from the same response (filter out the focused user;
 * P50 of the remaining users' per-bucket values).
 *
 * Without a user filter the chart shows one series per user; once
 * the user picks a row (or the URL carries `?user_id=...`) we
 * collapse to a single series + overlay.
 */

import { useMemo } from "react";
import { Lightbulb } from "lucide-react";

import {
  useTelemetryAggSessions,
  useTelemetryAggTools,
  type SessionsRow,
  type ToolsRow,
} from "@/lib/api/telemetry-agg";
import { dimensionToGroupBy } from "@/lib/composer";

import { ChartEmptyState } from "../charts/chart-empty-state";
import {
  GHOST_COLOR,
  formatMetricLabel,
  type ChartDatum,
  type ChartSeries,
} from "../charts/chart-shared";
import { LineChart } from "../charts/line";
import { bucketParam, windowToParams, type PresetProps } from "./preset-shared";

/**
 * Compute a P50 ghost series across all rows *excluding* the focused
 * user (so the ghost is a meaningful baseline, not a leaky echo of
 * the live series).
 */
function computeP50Ghost(
  rows: SessionsRow[],
  excludeUserId: string | undefined,
  xLabels: string[],
): ChartSeries {
  // Group by bucket, then by user. For each bucket compute the P50
  // across users. Values are aligned to `xLabels` so the series
  // satisfies the ChartSeries contract (values.length == xLabels.length)
  // even when the focused user has buckets unique to them.
  const buckets = new Map<string, Map<string, number>>();
  for (const row of rows) {
    if (excludeUserId && row.dimensions.user_id === excludeUserId) continue;
    const userId = (row.dimensions.user_id as string) ?? "_anon";
    let perUser = buckets.get(row.bucket);
    if (!perUser) {
      perUser = new Map();
      buckets.set(row.bucket, perUser);
    }
    perUser.set(userId, row.metrics.sessions ?? 0);
  }
  const values = xLabels.map((b) => {
    const samples = [...(buckets.get(b)?.values() ?? [])].sort((a, b) => a - b);
    if (samples.length === 0) return 0;
    const mid = Math.floor(samples.length / 2);
    return samples.length % 2 === 0
      ? (samples[mid - 1] + samples[mid]) / 2
      : samples[mid];
  });
  return {
    key: "p50-ghost",
    label: "Org P50",
    values,
    ghost: true,
    color: GHOST_COLOR,
  };
}

export function PerEngineerCoachingPreset({ state, onDrilldown }: PresetProps) {
  const window = windowToParams(state.window);
  const groupBy = dimensionToGroupBy(state.dimension);
  const focusUser = state.filters.user;

  // Always fetch the un-filtered view so the ghost overlay has a
  // proper population to compute P50 over. The focused-user filter
  // is applied client-side at chart-pivot time.
  const sessions = useTelemetryAggSessions({
    bucket: bucketParam(state),
    from: window.from,
    to: window.to,
    repo_name: state.filters.repo,
    // Per-engineer coaching is intrinsically grouped by user — the
    // P50 ghost is meaningless without per-user breakdown.
    group_by: groupBy === "user" ? "user" : "user",
  });

  // Top tools the focused user reaches for, vs org averages.
  const tools = useTelemetryAggTools({
    bucket: bucketParam(state),
    from: window.from,
    to: window.to,
    user_id: focusUser,
    repo_name: state.filters.repo,
    group_by: "tool",
  });
  const orgTools = useTelemetryAggTools({
    bucket: bucketParam(state),
    from: window.from,
    to: window.to,
    repo_name: state.filters.repo,
    group_by: "tool",
  });

  const chart = useMemo((): ChartDatum => {
    const rows = sessions.data?.rows ?? [];
    if (rows.length === 0) return { xLabels: [], series: [] };

    // x: sorted bucket set across all rows.
    const xLabels = [...new Set(rows.map((r) => r.bucket))].sort();
    const xIndex = new Map(xLabels.map((b, i) => [b, i]));

    // Build per-user series. If focusUser is set, only its series
    // is live; everything else is suppressed.
    const perUserSeries = new Map<string, ChartSeries>();
    for (const row of rows) {
      const userId = (row.dimensions.user_id as string) ?? "anon";
      let s = perUserSeries.get(userId);
      if (!s) {
        s = {
          key: userId,
          label: `${userId.slice(0, 8)}…`,
          values: new Array(xLabels.length).fill(0),
        };
        perUserSeries.set(userId, s);
      }
      const idx = xIndex.get(row.bucket);
      if (idx !== undefined) {
        s.values[idx] = (row.metrics.sessions ?? 0) + s.values[idx];
      }
    }

    let series: ChartSeries[];
    if (focusUser) {
      const live = perUserSeries.get(focusUser);
      series = live ? [{ ...live, label: `${focusUser.slice(0, 8)}…` }] : [];
    } else {
      // Show the top-3 most active users so the chart isn't cluttered.
      series = [...perUserSeries.values()]
        .sort((a, b) => {
          const ta = a.values.reduce((acc, v) => acc + v, 0);
          const tb = b.values.reduce((acc, v) => acc + v, 0);
          return tb - ta;
        })
        .slice(0, 3);
    }

    // Always show ghost P50 baseline.
    const ghost = computeP50Ghost(rows, focusUser, xLabels);
    series.unshift(ghost);

    return { xLabels, series };
  }, [sessions.data, focusUser]);

  const toolMix = useMemo(() => {
    const myRows = tools.data?.rows;
    const orgRows = orgTools.data?.rows;
    if (!myRows || !orgRows) return [];

    function totalByTool(rs: ToolsRow[]) {
      const m = new Map<string, number>();
      let sum = 0;
      for (const r of rs) {
        const t = (r.dimensions.tool_name_canonical as string) ?? "(other)";
        const v = r.metrics.tool_calls ?? 0;
        m.set(t, (m.get(t) ?? 0) + v);
        sum += v;
      }
      return { m, sum };
    }
    const mine = totalByTool(myRows);
    const org = totalByTool(orgRows);
    const allTools = new Set([...mine.m.keys(), ...org.m.keys()]);
    return [...allTools]
      .map((name) => ({
        name,
        mine: (mine.m.get(name) ?? 0) / (mine.sum || 1),
        org: (org.m.get(name) ?? 0) / (org.sum || 1),
      }))
      .filter((r) => r.mine + r.org > 0.005)
      .sort((a, b) => b.mine - a.mine)
      .slice(0, 6);
  }, [tools.data, orgTools.data]);

  if (sessions.isLoading && !sessions.data)
    return <ChartEmptyState variant="loading" />;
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
            {focusUser ? `${focusUser.slice(0, 8)}…` : "Top users"} —
            sessions per {state.bucket}{" "}
            <span className="text-xs font-normal text-muted-foreground">
              (org P50 dashed)
            </span>
          </h3>
          {focusUser ? (
            <button
              type="button"
              className="text-xs text-muted-foreground hover:text-foreground"
              onClick={() =>
                onDrilldown?.({
                  filters: { ...state.filters, user: undefined },
                })
              }
            >
              ← back to team view
            </button>
          ) : null}
        </header>
        <LineChart
          data={chart}
          bucket={state.bucket}
          onLegendClick={(userKey) => {
            if (userKey === "p50-ghost") return;
            onDrilldown?.({
              filters: { ...state.filters, user: userKey },
            });
          }}
        />
      </section>

      <section>
        <header className="mb-3">
          <h3 className="text-sm font-medium [text-wrap:balance]">Tool mix</h3>
          <p className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]">
            Top tools by share of calls — your distribution next to the org average.
          </p>
        </header>
        {toolMix.length === 0 ? (
          <ChartEmptyState variant="empty" message="No tool calls in this window." />
        ) : (
          <ul role="list" className="divide-y rounded-lg border">
            {toolMix.map((row) => {
              const diff = row.mine - row.org;
              const direction = Math.abs(diff) < 0.01 ? "flat" : diff > 0 ? "more" : "less";
              return (
                <li
                  key={row.name}
                  className="grid grid-cols-[1fr_auto_auto_auto] items-center gap-3 px-3 py-2 text-sm"
                >
                  <span className="truncate font-medium text-foreground/90">
                    {row.name}
                  </span>
                  <span
                    className="text-foreground"
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    you {(row.mine * 100).toFixed(0)}%
                  </span>
                  <span
                    className="text-muted-foreground"
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    org {(row.org * 100).toFixed(0)}%
                  </span>
                  <span
                    className={
                      direction === "more"
                        ? "text-emerald-600"
                        : direction === "less"
                          ? "text-amber-600"
                          : "text-muted-foreground"
                    }
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {direction === "flat"
                      ? "→"
                      : direction === "more"
                        ? "+"
                        : ""}
                    {direction === "flat"
                      ? ""
                      : `${(diff * 100).toFixed(0)}pp`}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {focusUser ? (
        <section className="rounded-2xl border bg-muted/30 p-4">
          <header className="mb-2 flex items-center gap-2">
            <Lightbulb aria-hidden className="size-4 text-amber-600" />
            <h3 className="text-sm font-medium">Suggestions</h3>
          </header>
          <ul className="space-y-1.5 text-sm text-foreground/80 [text-wrap:pretty]">
            {toolMix.slice(0, 3).map((r) => (
              <li key={r.name}>
                {r.mine - r.org > 0.05
                  ? `you use ${r.name} more than P50 (${formatMetricLabel(
                      (r.mine - r.org) * 100,
                    )}pp) — keep`
                  : r.org - r.mine > 0.05
                    ? `you use ${r.name} less than P50 (${formatMetricLabel(
                        (r.org - r.mine) * 100,
                      )}pp) — try it on big tasks`
                    : `${r.name} usage is at P50`}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
