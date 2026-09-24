"use client";

/**
 * Preset 1: Tool/Skill investment roadmap.
 *
 * "Which tools/skills should we build more of, and which are getting
 * no traction?"
 *
 * Batches the per-tool and per-skill rollups into a single
 * `useTelemetryAggBatch` call (NEURA-655), then computes a
 * week-over-week growth percentage per series and surfaces the top
 * three growers with a star, the "worth investing more in" signal
 * from the wireframe.
 */

import { useMemo } from "react";
import { ArrowUpRight, Sparkles } from "lucide-react";

import {
  scopeParam,
  selectFromBatch,
  useCanReadOrg,
  useTelemetryAggBatch,
  type AggResponse,
  type BatchAggQuery,
  type SkillsDimensions,
  type SkillsMetrics,
  type ToolsDimensions,
  type ToolsMetrics,
} from "@/lib/api/telemetry-agg";
import { dimensionToGroupBy } from "@/lib/composer";
import { cn } from "@/lib/utils";

import { ChartEmptyState } from "@/components/charts/chart-empty-state";
import {
  formatMetricLabel,
  pivotAggToChart,
  seriesColor,
  type ChartSeries,
} from "@/components/charts/chart-shared";
import { StackedBarChart } from "@/components/charts/stacked-bar";
import { TruncationNotice } from "@/components/charts/truncation-notice";
import {
  bucketParam,
  ScopeChip,
  windowToParams,
  type PresetProps,
} from "./preset-shared";

const STAR_THRESHOLD_PCT = 30;

interface GrowthRow {
  key: string;
  label: string;
  total: number;
  growthPct: number | null;
  color: string;
}

/**
 * Rank series by volume and annotate each with a half-over-half growth
 * percentage. Exported for unit tests — it carries the whole analytical
 * claim of this preset ("worth investing more in"), so its edges are
 * pinned rather than inferred from the rendered list.
 *
 * Invariants the tests hold to:
 * - Rows come back sorted by `total` DESC, *not* by growth.
 * - Fewer than two buckets means no comparison is possible:
 *   `growthPct` is `null` and `total` is the plain sum.
 * - The split is `mid = floor(n / 2)`, so an odd-length series puts the
 *   extra bucket in the *newer* half.
 * - A series that starts from zero reports exactly `100` (a "new
 *   entrant" sentinel), never `Infinity`; zero-to-zero reports `0`.
 * - `color` is resolved from the pre-sort index, so an explicit
 *   `s.color` survives the reordering.
 */
export function computeGrowth(series: ChartSeries[]): GrowthRow[] {
  return series
    .map((s, idx) => {
      // Split values into halves: older half vs newer half. Growth
      // is the percent delta of the totals. We pick halves (not
      // last-7-vs-prev-7-day) so the calculation is window-agnostic.
      const n = s.values.length;
      if (n < 2) {
        return {
          key: s.key,
          label: s.label,
          total: s.values.reduce((a, b) => a + b, 0),
          growthPct: null,
          color: seriesColor(idx, s.color),
        };
      }
      const mid = Math.floor(n / 2);
      const older = s.values.slice(0, mid).reduce((a, b) => a + b, 0);
      const newer = s.values.slice(mid).reduce((a, b) => a + b, 0);
      const total = older + newer;
      const growthPct =
        older === 0
          ? newer > 0
            ? 100 // arbitrary "new entrant" signal
            : 0
          : ((newer - older) / older) * 100;
      return {
        key: s.key,
        label: s.label,
        total,
        growthPct,
        color: seriesColor(idx, s.color),
      };
    })
    .sort((a, b) => b.total - a.total);
}

export function ToolSkillRoadmapPreset({ state, onDrilldown }: PresetProps) {
  const window = windowToParams(state.window);
  const groupBy = dimensionToGroupBy(state.dimension);
  // "Which tools should *we* build more of" is an org question, and
  // only an admin's rows can answer it. `user_id` is no longer read in
  // isolation — under the default `scope=self` a foreign id is a 403 —
  // so the scope is stated explicitly here, exactly as in
  // team-productivity, and the copy below drops to "your" without it.
  const canReadOrg = useCanReadOrg();
  const filterUser = state.filters.user;
  const scope = filterUser ? "user" : canReadOrg ? "org" : "self";

  // NEURA-655: batched fan-out. Slot 0 = tools, slot 1 = skills.
  const batchQueries = useMemo<BatchAggQuery[]>(
    () => [
      {
        primitive: "tools",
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
      {
        primitive: "skills",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          ...scopeParam(scope),
          user_id: filterUser,
          repo_name: state.filters.repo,
          group_by: "skill",
          limit: 200,
        },
      },
    ],
    [state, window, groupBy, scope, filterUser],
  );
  const batch = useTelemetryAggBatch(batchQueries);

  const toolsData = selectFromBatch<AggResponse<ToolsDimensions, ToolsMetrics>>(
    batch.data,
    0,
  );
  const skillsData = selectFromBatch<AggResponse<SkillsDimensions, SkillsMetrics>>(
    batch.data,
    1,
  );
  const toolsError = batch.data?.responses[0]?.error ?? null;

  const toolsChart = useMemo(
    () =>
      pivotAggToChart(
        toolsData ?? undefined,
        ["tool_calls"],
        (d) => (d.tool_name_canonical as string) ?? "(other)",
      ),
    [toolsData],
  );

  const skillsChart = useMemo(
    () =>
      pivotAggToChart(
        skillsData ?? undefined,
        ["invocations"],
        (d) => (d.skill_name as string) ?? "(unspecified)",
      ),
    [skillsData],
  );

  const toolGrowth = useMemo(() => computeGrowth(toolsChart.series), [toolsChart]);
  const skillGrowth = useMemo(() => computeGrowth(skillsChart.series), [skillsChart]);

  if (batch.isLoading && !batch.data) return <ChartEmptyState variant="loading" />;
  if (batch.error)
    return (
      <ChartEmptyState
        variant="error"
        message={
          batch.error.status === 503
            ? "Telemetry isn't wired in this environment yet."
            : `Couldn't load tool calls: ${batch.error.message}`
        }
      />
    );
  if (toolsError)
    return (
      <ChartEmptyState
        variant="error"
        message={`Couldn't load tool calls: ${toolsError.message}`}
      />
    );

  return (
    <div className="space-y-6">
      <TruncationNotice truncated={toolsData?.truncated || skillsData?.truncated} />
      <div>
        <header className="mb-2 flex items-baseline justify-between gap-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Tool calls per {state.bucket}, by canonical tool
            {canReadOrg || filterUser ? null : <ScopeChip />}
          </h3>
          <span
            className="text-xs text-muted-foreground"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {toolsData?.total_buckets ?? 0} buckets · {toolsData?.total_dimensions ?? 0} tools
          </span>
        </header>
        <StackedBarChart
          data={toolsChart}
          bucket={state.bucket}
          onBarClick={() =>
            onDrilldown?.({
              filters: { ...state.filters, repo: state.filters.repo },
              dimension: "tool_canonical",
            })
          }
          onLegendClick={() =>
            onDrilldown?.({
              dimension: "tool_canonical",
              filters: {
                ...state.filters,
              },
            })
          }
        />
      </div>

      <GrowthRail rows={toolGrowth} title="Tool adoption, week-over-week" />

      <div>
        <header className="mb-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Skill invocations (slash + preload + tool)
          </h3>
        </header>
        {batch.isLoading && !skillsData ? (
          <ChartEmptyState variant="loading" />
        ) : (
          <GrowthRail rows={skillGrowth} title="" compact />
        )}
      </div>
    </div>
  );
}

function GrowthRail({
  rows,
  title,
  compact = false,
}: {
  rows: GrowthRow[];
  title: string;
  compact?: boolean;
}) {
  if (rows.length === 0) {
    return <ChartEmptyState variant="empty" message="Nothing recorded yet." />;
  }
  // Star top 3 fastest growers above the threshold.
  const starKeys = new Set(
    rows
      .filter((r) => r.growthPct !== null && r.growthPct >= STAR_THRESHOLD_PCT)
      .slice(0, 3)
      .map((r) => r.key),
  );
  return (
    <section>
      {title ? (
        <h4 className="mb-3 text-xs uppercase tracking-wide text-muted-foreground">
          {title}
        </h4>
      ) : null}
      <ul className={cn("space-y-1.5", compact ? "text-xs" : "text-sm")}>
        {rows.slice(0, compact ? 8 : 10).map((r) => (
          <li
            key={r.key}
            className="grid grid-cols-[1fr_auto_auto_auto] items-center gap-3 rounded-lg px-2 py-1.5 hover:bg-muted/40"
            style={{
              transitionProperty: "background-color",
              transitionDuration: "120ms",
              transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
            }}
          >
            <div className="flex min-w-0 items-center gap-2">
              <span
                aria-hidden
                className="inline-block size-2.5 shrink-0 rounded-[2px]"
                style={{ backgroundColor: r.color }}
              />
              <span className="truncate font-medium text-foreground/90">{r.label}</span>
            </div>
            <span
              className="text-muted-foreground"
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {formatMetricLabel(r.total)}
            </span>
            <GrowthBadge growthPct={r.growthPct} />
            {starKeys.has(r.key) ? (
              <span
                title="High growth, worth investing more in"
                className="inline-flex items-center gap-1 text-surface-warning-foreground"
              >
                <Sparkles aria-hidden className="size-3" />
              </span>
            ) : (
              <span aria-hidden />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function GrowthBadge({ growthPct }: { growthPct: number | null }) {
  if (growthPct === null || !Number.isFinite(growthPct)) {
    return (
      <span className="text-xs text-muted-foreground" aria-label="No prior data">, </span>
    );
  }
  const positive = growthPct > 1;
  const flat = Math.abs(growthPct) <= 1;
  const negative = growthPct < -1;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-xs",
        positive && "text-surface-success-foreground",
        negative && "text-destructive",
        flat && "text-muted-foreground",
      )}
      style={{ fontVariantNumeric: "tabular-nums" }}
    >
      {positive ? <ArrowUpRight aria-hidden className="size-3" /> : null}
      {flat ? "→" : `${growthPct > 0 ? "+" : ""}${Math.round(growthPct)}%`}
    </span>
  );
}
