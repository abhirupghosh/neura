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
 *
 * ## Scope honesty
 *
 * Every org-wide claim on this screen — the P50 ghost, the "org %"
 * tool-mix column, the P50-relative suggestions — is only true if the
 * backend actually returned rows for more than one user. It does that
 * only for an org-admin asking with `scope=org`. `useCanReadOrg()`
 * answers that question from the server-side capability probe, and
 * when it says no we drop those comparisons entirely rather than
 * render them against a population of one (which silently produced a
 * flat-zero ghost and an "everything is exactly at P50" list).
 */

import { useMemo } from "react";
import { Lightbulb } from "lucide-react";

import {
  scopeParam,
  selectFromBatch,
  useCanReadOrg,
  useOwnUserId,
  useTelemetryAggBatch,
  type AggResponse,
  type BatchAggQuery,
  type SessionsDimensions,
  type SessionsMetrics,
  type SessionsRow,
  type ToolsDimensions,
  type ToolsMetrics,
  type ToolsRow,
} from "@/lib/api/telemetry-agg";

import { ChartEmptyState } from "@/components/charts/chart-empty-state";
import {
  GHOST_COLOR,
  formatMetricLabel,
  userLabel,
  type ChartDatum,
  type ChartSeries,
} from "@/components/charts/chart-shared";
import { LineChart } from "@/components/charts/line";
import { TruncationNotice } from "@/components/charts/truncation-notice";
import { bucketParam, windowToParams, type PresetProps } from "./preset-shared";

/**
 * Compute a P50 ghost series across all rows *excluding* the focused
 * user (so the ghost is a meaningful baseline, not a leaky echo of
 * the live series).
 *
 * Returns `null` when the excluded set leaves **no peer samples at
 * all**. There is no median of an empty population, and drawing one
 * anyway is exactly the bug this preset is being cured of. The
 * `canReadOrg` gate at the call site does not cover this on its own:
 * it answers "may this caller see other people's rows?", not "are
 * there other people's rows here?". An admin who filters to a repo
 * only one engineer touched and then focuses that engineer has the
 * permission and an empty peer set — and the previous code drew a
 * flat-zero dashed line labelled "org P50" across it.
 *
 * Exported for unit tests. Invariants they hold to:
 * - `values.length === xLabels.length` whenever a series comes back —
 *   the ChartSeries contract the caller relies on.
 * - Median is the middle sample for an odd count, the mean of the two
 *   middle samples for an even one.
 * - Samples are keyed `(bucket, user_id)`; a repeated pair overwrites
 *   rather than sums, and a row with no `user_id` collapses into a
 *   single `"_anon"` sample.
 * - A bucket with no samples still reads `0` *within* an otherwise
 *   populated series. That is a narrower falsehood than a flat-zero
 *   line, and fixing it properly needs the chart layer to carry gaps
 *   (`values: (number | null)[]`) rather than being patched here.
 */
export function computeP50Ghost(
  rows: SessionsRow[],
  excludeUserId: string | undefined,
  xLabels: string[],
): ChartSeries | null {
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
  // No peers anywhere in the window → no baseline exists. Say nothing
  // rather than say zero.
  if (buckets.size === 0) return null;
  const values = xLabels.map((b) => {
    const samples = [...(buckets.get(b)?.values() ?? [])].toSorted((a, b) => a - b);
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
  const focusUser = state.filters.user;
  const canReadOrg = useCanReadOrg();
  // Every series label and the section heading name a person; this is
  // what lets them say "You" for the caller rather than a raw id.
  const ownUserId = useOwnUserId();

  // NEURA-655: sequential SWR hooks → one batched POST.
  //
  // Slot 0, sessions. `scope=org` for an admin so the P50 ghost has a
  //   real population; `scope=self` otherwise (the server would 403
  //   an org read, and one user's rows are not a median).
  // Slot 1, tools for the user under the microscope.
  // Slot 2, tools org-wide for the mix comparison — ADMIN ONLY, and
  //   therefore conditionally present. `orgToolsIndex` below keeps
  //   the slot mapping honest when it is omitted.
  //
  // Note: we don't pass `user_id` into slot 0 even when focusUser is
  // set, that's intentional. The P50 ghost is meaningless without
  // every user's per-bucket sample, and `scope=org` rejects a
  // `user_id` predicate outright.
  const batchQueries = useMemo<BatchAggQuery[]>(() => {
    const queries: BatchAggQuery[] = [
      {
        primitive: "sessions",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          ...scopeParam(canReadOrg ? "org" : "self"),
          repo_name: state.filters.repo,
          // Per-engineer coaching is intrinsically grouped by user, // the P50 ghost is meaningless without per-user breakdown.
          group_by: "user",
        },
      },
      {
        primitive: "tools",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          // The filter is forwarded verbatim whenever it is set, the
          // way team-productivity does it. A non-admin never reaches
          // here with somebody else's id — the page drops a foreign
          // `?user_id=` before any preset sees it and says so — so
          // `scope=user` is always a request the server can grant, and
          // if that ever stops being true we want its 403, not this
          // section quietly answering with the caller's own tools
          // under another engineer's heading.
          ...(focusUser ? { user_id: focusUser, ...scopeParam("user") } : {}),
          repo_name: state.filters.repo,
          group_by: "tool",
        },
      },
    ];
    if (canReadOrg) {
      queries.push({
        primitive: "tools",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          ...scopeParam("org"),
          repo_name: state.filters.repo,
          group_by: "tool",
        },
      });
    }
    return queries;
  }, [state, window, focusUser, canReadOrg]);
  const batch = useTelemetryAggBatch(batchQueries);

  // Slot 2 only exists for an admin; -1 disables the lookup entirely.
  const orgToolsIndex = canReadOrg ? 2 : -1;

  const sessionsData = selectFromBatch<AggResponse<SessionsDimensions, SessionsMetrics>>(
    batch.data,
    0,
  );
  const toolsData = selectFromBatch<AggResponse<ToolsDimensions, ToolsMetrics>>(
    batch.data,
    1,
  );
  const orgToolsData =
    orgToolsIndex >= 0
      ? selectFromBatch<AggResponse<ToolsDimensions, ToolsMetrics>>(
          batch.data,
          orgToolsIndex,
        )
      : null;
  const sessionsError = batch.data?.responses[0]?.error ?? null;

  const chart = useMemo((): ChartDatum & { hasGhost: boolean } => {
    const rows = (sessionsData?.rows as SessionsRow[] | undefined) ?? [];
    if (rows.length === 0) return { xLabels: [], series: [], hasGhost: false };

    // x: sorted bucket set across all rows.
    const xLabels = [...new Set(rows.map((r) => r.bucket))].toSorted();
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
          // `anon` is this function's local sentinel for a row with no
          // user_id. It names nobody, so it must not be dressed up as
          // a teammate's short id.
          label: userId === "anon" ? "Unknown user" : userLabel(userId, ownUserId),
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
      series = live ? [{ ...live, label: userLabel(focusUser, ownUserId) }] : [];
    } else {
      // Show the top-3 most active users so the chart isn't cluttered.
      series = [...perUserSeries.values()]
        .toSorted((a, b) => {
          const ta = a.values.reduce((acc, v) => acc + v, 0);
          const tb = b.values.reduce((acc, v) => acc + v, 0);
          return tb - ta;
        })
        .slice(0, 3);
    }

    // The P50 baseline is only a baseline when the response actually
    // spans more than the caller. Two conditions, and both have to
    // hold:
    //
    //   1. `canReadOrg` — without the admin role the server scoped
    //      the response to one user, so there is nothing to compare
    //      against and asking is pointless.
    //   2. `computeP50Ghost` found peers. Permission is not
    //      population: an admin whose repo filter narrows the window
    //      to a single engineer has the role and an empty peer set,
    //      and the median of nothing used to render as a flat-zero
    //      dashed line labelled "org P50".
    //
    // `hasGhost` is what the header label and the P50-relative
    // suggestions key off, so the copy can never out-claim the data.
    const ghost = canReadOrg ? computeP50Ghost(rows, focusUser, xLabels) : null;
    if (ghost) series.unshift(ghost);

    return { xLabels, series, hasGhost: ghost !== null };
  }, [sessionsData, focusUser, canReadOrg, ownUserId]);

  const toolMix = useMemo(() => {
    const myRows = toolsData?.rows as ToolsRow[] | undefined;
    // No org slot for a non-admin — the comparison column is dropped
    // below, so an empty org population is the correct input here.
    const orgRows = canReadOrg
      ? (orgToolsData?.rows as ToolsRow[] | undefined)
      : [];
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
    const rows: Array<{ name: string; mine: number; org: number }> = [];
    for (const name of allTools) {
      const row = {
        name,
        mine: (mine.m.get(name) ?? 0) / (mine.sum || 1),
        org: (org.m.get(name) ?? 0) / (org.sum || 1),
      };
      if (row.mine + row.org > 0.005) rows.push(row);
    }
    return rows
      .toSorted((a, b) => b.mine - a.mine)
      .slice(0, 6);
  }, [toolsData, orgToolsData, canReadOrg]);

  if (batch.isLoading && !batch.data) return <ChartEmptyState variant="loading" />;
  if (batch.error)
    return (
      <ChartEmptyState
        variant="error"
        message={
          batch.error.status === 503
            ? "Telemetry isn't wired in this environment yet."
            : `Couldn't load sessions: ${batch.error.message}`
        }
      />
    );
  if (sessionsError)
    return (
      <ChartEmptyState
        variant="error"
        message={`Couldn't load sessions: ${sessionsError.message}`}
      />
    );

  return (
    <div className="space-y-8">
      {/* The "Showing your sessions…" note that used to live here is
          now rendered once by the analytics page, above whichever
          preset is active — see `ScopeNote` in `preset-shared`. Kept
          here it printed twice for this preset and zero times for the
          other three. */}
      {/* Every slot, not just the headline one. The tool-mix
          percentages divide one slot by another, so a cap on *either*
          side makes "you X% / org Y%" a comparison between two
          differently-clipped populations — and the P50-relative
          suggestions inherit that error silently. */}
      <TruncationNotice
        truncated={
          sessionsData?.truncated ||
          toolsData?.truncated ||
          orgToolsData?.truncated
        }
      />
      <section>
        <header className="mb-2 flex items-baseline justify-between gap-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            {/* "Top users" over a self-scoped response is a population
                of one wearing a plural. */}
            {focusUser
              ? userLabel(focusUser, ownUserId)
              : canReadOrg
                ? "Top users"
                : "You"}
            , sessions per {state.bucket}
            {chart.hasGhost ? (
              <>
                {" "}
                <span className="text-xs font-normal text-muted-foreground">
                  (org P50 dashed)
                </span>
              </>
            ) : null}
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
              {canReadOrg ? "← back to team view" : "← clear user filter"}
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
          <h3 className="text-sm font-medium [text-wrap:balance]">
            {canReadOrg ? "Tool mix" : "Your tool mix"}
          </h3>
          <p className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]">
            {canReadOrg
              ? "Top tools by share of calls, your distribution next to the org average."
              : "Top tools by share of your calls."}
          </p>
        </header>
        {toolMix.length === 0 ? (
          <ChartEmptyState variant="empty" message="No tool calls in this window." />
        ) : (
          <ul className="divide-y rounded-lg border">
            {toolMix.map((row) => {
              const diff = row.mine - row.org;
              const direction = Math.abs(diff) < 0.01 ? "flat" : diff > 0 ? "more" : "less";
              return (
                <li
                  key={row.name}
                  className={
                    canReadOrg
                      ? "grid grid-cols-[1fr_auto_auto_auto] items-center gap-3 px-3 py-2 text-sm"
                      : "grid grid-cols-[1fr_auto] items-center gap-3 px-3 py-2 text-sm"
                  }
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
                  {canReadOrg ? (
                    <>
                      <span
                        className="text-muted-foreground"
                        style={{ fontVariantNumeric: "tabular-nums" }}
                      >
                        org {(row.org * 100).toFixed(0)}%
                      </span>
                      <span
                        className={
                          direction === "more"
                            ? "text-surface-success-foreground"
                            : direction === "less"
                              ? "text-surface-warning-foreground"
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
                    </>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {/* Every bullet below is phrased relative to the org P50. With
          no org population the list degenerates to "…is at P50" for
          every tool — the exact false claim this preset is being
          cured of — so it is dropped rather than softened. Gated on
          `chart.hasGhost` (a real peer population) rather than on
          `canReadOrg` (a permission): an admin can hold the role and
          still be looking at a window containing one engineer. */}
      {focusUser && chart.hasGhost ? (
        <section className="rounded-2xl border bg-muted/30 p-4">
          <header className="mb-2 flex items-center gap-2">
            <Lightbulb aria-hidden className="size-4 text-surface-warning-foreground" />
            <h3 className="text-sm font-medium">Suggestions</h3>
          </header>
          <ul className="space-y-1.5 text-sm text-foreground/80 [text-wrap:pretty]">
            {toolMix.slice(0, 3).map((r) => (
              <li key={r.name}>
                {r.mine - r.org > 0.05
                  ? `you use ${r.name} more than P50 (${formatMetricLabel(
                      (r.mine - r.org) * 100,
                    )}pp), keep`
                  : r.org - r.mine > 0.05
                    ? `you use ${r.name} less than P50 (${formatMetricLabel(
                        (r.org - r.mine) * 100,
                      )}pp), try it on big tasks`
                    : `${r.name} usage is at P50`}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
