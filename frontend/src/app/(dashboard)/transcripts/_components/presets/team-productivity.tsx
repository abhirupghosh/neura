"use client";

/**
 * Preset 2: Team productivity / adoption.
 *
 * "Is the org actually using agents, and how heavily?"
 *
 * Three stacked sections:
 *   1. Sessions per day line chart (the headline curve).
 *   2. Parallelism overlay, peak concurrent sessions per user-day,
 *      surfaced as a top-N list with the longest overlap minutes.
 *   3. Token consumption area chart (input + output + cache split).
 *
 * The wireframe spec calls these out as distinct visual zones rather
 * than overlaying everything on one chart, the metrics have very
 * different scales (1-10 sessions vs millions of tokens) and the
 * legend would be impossible to parse.
 */

import { useMemo } from "react";

import {
  scopeParam,
  selectFromBatch,
  useCanReadOrg,
  useOwnUserId,
  useTelemetryAggBatch,
  type AggResponse,
  type BatchAggQuery,
  type ParallelismResponse,
  type SessionsDimensions,
  type SessionsMetrics,
  type TokensDimensions,
  type TokensMetrics,
} from "@/lib/api/telemetry-agg";
import { dimensionToGroupBy } from "@/lib/composer";

import { AreaChart } from "@/components/charts/area";
import { ChartEmptyState } from "@/components/charts/chart-empty-state";
import {
  formatMetricLabel,
  pivotAggToChart,
  userLabel,
} from "@/components/charts/chart-shared";
import { LineChart } from "@/components/charts/line";
import { TruncationNotice } from "@/components/charts/truncation-notice";
import {
  bucketParam,
  ScopeChip,
  windowToParams,
  type PresetProps,
} from "./preset-shared";

export function TeamProductivityPreset({ state }: PresetProps) {
  const window = windowToParams(state.window);
  const groupBy = dimensionToGroupBy(state.dimension);
  // Whether "team" is a word this caller has earned. Without the
  // admin role the backend scopes every row to them, so the copy
  // below says "you" and the sub-queries ask for `self` rather than
  // an org read the server would 403.
  const canReadOrg = useCanReadOrg();
  // Lets the legend and the parallelism list say "You" for the
  // caller's own rows instead of printing a bare id hash at them.
  const ownUserId = useOwnUserId();
  // A named user filter is always forwarded verbatim. `scope=user` is
  // free when the id is the caller's own and a 403 otherwise — which
  // the per-slot error UI renders legibly. Dropping the filter here
  // instead would show the caller their OWN rows under someone
  // else's filter chip, which is the relabelling we are removing.
  const filterUser = state.filters.user;
  const rowScope = filterUser ? "user" : canReadOrg ? "org" : "self";
  // Copy is derived from the scope actually requested, never from the
  // permission. An admin who filters to one engineer sends
  // `scope=user`, and "across the team" over one person's rows is the
  // same relabelling this preset is being cured of.
  const isTeamWide = rowScope === "org";

  // NEURA-655: three sequential SWR hooks → one batched POST. The
  // ordering here is the contract, `selectFromBatch(batch.data, 0)`
  // returns sessions, `(..., 1)` tokens, `(..., 2)` parallelism. Keep
  // the indices in sync with the queries array if a hook is added.
  const batchQueries = useMemo<BatchAggQuery[]>(
    () => [
      {
        primitive: "sessions",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          ...scopeParam(rowScope),
          user_id: filterUser,
          repo_name: state.filters.repo,
          group_by: groupBy,
        },
      },
      {
        primitive: "tokens",
        params: {
          bucket: bucketParam(state),
          from: window.from,
          to: window.to,
          ...scopeParam(rowScope),
          user_id: filterUser,
          repo_name: state.filters.repo,
          group_by: "none",
        },
      },
      {
        primitive: "parallelism",
        params: {
          ...scopeParam(rowScope),
          user_id: filterUser,
          from: window.from,
          to: window.to,
        },
      },
    ],
    [state, window, groupBy, rowScope, filterUser],
  );

  const batch = useTelemetryAggBatch(batchQueries);

  const sessionsData = selectFromBatch<AggResponse<SessionsDimensions, SessionsMetrics>>(
    batch.data,
    0,
  );
  const tokensData = selectFromBatch<AggResponse<TokensDimensions, TokensMetrics>>(
    batch.data,
    1,
  );
  const parallelismData = selectFromBatch<ParallelismResponse>(batch.data, 2);

  // Per-slot error surfaces so the section-level error UI matches the
  // pre-NEURA-655 behaviour. A slot may error while the rest of the
  // batch succeeds, keep that legibility instead of failing the whole
  // page on one bad sub-query.
  const sessionsError = batch.data?.responses[0]?.error ?? null;
  const tokensError = batch.data?.responses[1]?.error ?? null;
  const parallelismError = batch.data?.responses[2]?.error ?? null;

  const sessionsChart = useMemo(
    () =>
      pivotAggToChart(
        sessionsData ?? undefined,
        ["sessions"],
        (d) =>
          state.dimension !== "user"
            ? "Sessions"
            : d.user_id
              ? userLabel(d.user_id as string, ownUserId)
              : // A sessions row with no user_id names nobody; it must
                // not read as a teammate whose id happens to be blank.
                "Unknown user",
      ),
    [sessionsData, state.dimension, ownUserId],
  );

  const tokensChart = useMemo(() => {
    if (!tokensData) return { xLabels: [], series: [] };
    // Tokens is a single dimension (model) but with four metrics, // we render each metric as its own series for the area stack.
    const datum = pivotAggToChart(
      tokensData,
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
  }, [tokensData]);

  const topParallelDays = useMemo(() => {
    const rows = parallelismData?.rows ?? [];
    return rows
      .toSorted(
        (a, b) =>
          b.peak_concurrent_sessions - a.peak_concurrent_sessions ||
          b.total_overlap_minutes - a.total_overlap_minutes,
      )
      .slice(0, 6);
  }, [parallelismData]);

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
      <TruncationNotice
        truncated={sessionsData?.truncated || tokensData?.truncated}
      />
      <section>
        <header className="mb-2 flex items-baseline justify-between gap-2">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            Active sessions per {state.bucket}
            {isTeamWide ? null : <ScopeChip />}
          </h3>
          <span
            className="text-xs text-muted-foreground"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {sessionsData?.total_buckets ?? 0} buckets
          </span>
        </header>
        <LineChart data={sessionsChart} bucket={state.bucket} />
      </section>

      <section>
        <header className="mb-3">
          <h3 className="text-sm font-medium [text-wrap:balance]">
            {isTeamWide
              ? "Peak concurrent sessions per user-day"
              : "Your peak concurrent sessions per day"}
          </h3>
          <p
            className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {/* "Top 0 parallel days" is not a description of an empty
                result, it is a broken sentence. At zero the count
                drops and the `ChartEmptyState` below carries the
                zero-state copy on its own. */}
            {topParallelDays.length > 0
              ? `Top ${topParallelDays.length} parallel days · how many tools ran in flight at once`
              : "How many tools ran in flight at once"}
          </p>
          {/* `telemetry_fact_parallelism` is keyed on (user_id, day)
              and carries no repo dimension, so the repo filter cannot
              reach this panel. Saying so beats letting the active
              filter chip imply a narrowing that never happened. */}
          {state.filters.repo ? (
            <p className="mt-1 text-xs text-muted-foreground [text-wrap:pretty]">
              Overlap is measured per user-day across all repos — the{" "}
              {state.filters.repo} filter does not apply to this panel.
            </p>
          ) : null}
          <TruncationNotice
            className="mt-2"
            truncated={parallelismData?.truncated}
            message="Too many user-days for one response — the oldest days were dropped, so these rankings only cover the tail end of the selected window. Narrow the window for a complete ranking."
          />
        </header>
        {parallelismError ? (
          <ChartEmptyState
            variant="error"
            message={`Couldn't load parallelism: ${parallelismError.message}`}
          />
        ) : topParallelDays.length === 0 ? (
          <ChartEmptyState variant="empty" message="No parallel days recorded yet." />
        ) : (
          <ul className="divide-y rounded-lg border">
            {topParallelDays.map((row) => (
              <li
                key={`${row.user_id}-${row.day}`}
                className="grid grid-cols-[1fr_auto_auto_auto] items-baseline gap-4 px-3 py-2 text-sm"
              >
                <span
                  className="truncate font-medium text-foreground/90"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {userLabel(row.user_id, ownUserId)}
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
            {isTeamWide
              ? "Input / output / cache split across the team"
              : "Input / output / cache split for your sessions"}
          </p>
        </header>
        {batch.isLoading && !tokensData ? (
          <ChartEmptyState variant="loading" />
        ) : tokensError ? (
          <ChartEmptyState
            variant="error"
            message={`Couldn't load tokens: ${tokensError.message}`}
          />
        ) : (
          <AreaChart data={tokensChart} bucket={state.bucket} height={200} />
        )}
      </section>
    </div>
  );
}
