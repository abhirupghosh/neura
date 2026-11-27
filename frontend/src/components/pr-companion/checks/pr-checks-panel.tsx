"use client";

/**
 * CI checks panel for the PR companion page (NEURA-500 phase 8).
 *
 * Polls ``/api/prs/{owner}/{repo}/{number}/checks`` via SWR. While any
 * check is still running (``status !== 'completed'``) it self-refreshes
 * every 15 seconds; once everything has settled the interval drops to
 * zero so we don't keep hammering GitHub. The auto-refresh interval is
 * derived inside ``useMemo`` from the current SWR snapshot so flipping
 * is reactive without a manual ``useEffect``.
 *
 * Layout: a header strip (overall pill + summary count + "View on
 * GitHub") followed by collapsible groups, one per check app
 * (GitHub Actions, Greptile, etc.). Within each group the individual
 * rows render as their own ``<details>`` blocks via ``PrCheckRow``.
 */

import { useMemo } from "react";
import useSWR from "swr";
import { ChevronDown, ExternalLink, ListChecks } from "lucide-react";

import { fetchPRChecks, type PRCheckRun } from "@/lib/api/pr-diff";
import {
  computeOverallStatus,
  groupChecksByApp,
  type CheckGroup,
  type ChecksOverallStatus,
} from "@/lib/pr-checks";
import { cn } from "@/lib/utils";

import { PrCheckRow } from "./pr-check-row";
import { PrCheckStatusIcon } from "./pr-check-status-icon";
import { PrChecksSummaryPill } from "./pr-checks-summary-pill";

interface PrChecksPanelProps {
  owner: string;
  repo: string;
  prNumber: number;
}

const SECTION_SHELL_CLASS = "rounded-lg border bg-card p-4 text-card-foreground";
const LIVE_REFRESH_MS = 15_000;

function buildHeaderCount(runs: PRCheckRun[], overall: ChecksOverallStatus): string {
  if (runs.length === 0) return "No checks reported yet";
  const passing = runs.filter(
    (r) => r.status === "completed" && r.conclusion === "success"
  ).length;
  if (overall === "pending") {
    const pending = runs.filter((r) => r.status !== "completed").length;
    return `${pending} of ${runs.length} check${runs.length === 1 ? "" : "s"} running`;
  }
  return `${passing} of ${runs.length} check${runs.length === 1 ? "" : "s"} passing`;
}

export function PrChecksPanel({ owner, repo, prNumber }: PrChecksPanelProps) {
  const swrKey = useMemo(
    () => ["pr-checks", owner, repo, prNumber] as const,
    [owner, repo, prNumber]
  );

  const { data, error, isLoading } = useSWR(
    swrKey,
    () => fetchPRChecks(owner, repo, prNumber),
    {
      revalidateOnFocus: false,
      // refreshInterval is recomputed below from the latest snapshot
      // so it flips on/off without us managing a manual setInterval.
      refreshInterval: (latest) => {
        if (!latest?.check_runs) return 0;
        return latest.check_runs.some((r) => r.status !== "completed")
          ? LIVE_REFRESH_MS
          : 0;
      },
    }
  );

  // Wrap the fallback in its own memo so the [] sentinel keeps a stable
  // identity across renders (otherwise the downstream useMemos churn on
  // every render, per the react-hooks/exhaustive-deps lint).
  const runs = useMemo(() => data?.check_runs ?? [], [data]);
  const overall = useMemo(() => computeOverallStatus(runs), [runs]);
  const groups = useMemo(() => groupChecksByApp(runs), [runs]);
  const headerCount = buildHeaderCount(runs, overall);
  const settledEmpty = !error && !isLoading && runs.length === 0;

  const checksTabUrl = `https://github.com/${owner}/${repo}/pull/${prNumber}/checks`;

  return (
    <section
      aria-labelledby="pr-checks-heading"
      data-testid="pr-checks-panel"
      data-overall={overall}
      className={SECTION_SHELL_CLASS}
    >
      <header className="flex flex-wrap items-center gap-3">
        <div className="flex shrink-0 items-center gap-2">
          <ListChecks className="size-4 text-muted-foreground" aria-hidden />
          <h2
            id="pr-checks-heading"
            className="text-sm font-semibold text-foreground"
          >
            CI checks
          </h2>
        </div>
        {settledEmpty ? (
          <span
            className="min-w-0 flex-1 truncate text-xs text-muted-foreground"
            title="No checks yet for this commit."
          >
            No checks yet.
          </span>
        ) : (
          <>
            <PrChecksSummaryPill status={overall} />
            <span className="text-xs text-muted-foreground">{headerCount}</span>
          </>
        )}
        <a
          href={checksTabUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="ml-auto inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          View on GitHub <ExternalLink size={12} />
        </a>
      </header>

      {settledEmpty ? null : (
      <div className="mt-3">
        {error ? (
          <p className="text-sm text-destructive" role="alert">
            Failed to load CI checks. {error instanceof Error ? error.message : null}
          </p>
        ) : isLoading && runs.length === 0 ? (
          <p className="text-sm text-muted-foreground">Loading checks</p>
        ) : (
          <ul className="grid gap-2">
            {groups.map((group) => (
              <li key={group.appSlug}>
                <PrCheckGroup group={group} />
              </li>
            ))}
          </ul>
        )}
      </div>
      )}
    </section>
  );
}

interface PrCheckGroupProps {
  group: CheckGroup;
}

function PrCheckGroup({ group }: PrCheckGroupProps) {
  // Group is open by default when anything is failing, pending, or
  // requires action — otherwise collapsed so passing groups don't
  // dominate the panel.
  const groupOverall = computeOverallStatus(group.runs);
  const defaultOpen =
    groupOverall === "failing" || groupOverall === "pending";

  // Synthesize a "group-level" status icon from the worst row.
  const headerStatus: "completed" | "in_progress" =
    group.summary.pending > 0 ? "in_progress" : "completed";

  return (
    <details
      open={defaultOpen}
      data-testid={`pr-check-group-${group.appSlug}`}
      data-overall={groupOverall}
      className={cn(
        "rounded-md border border-border bg-card/40",
        "[&>summary]:list-none [&>summary::-webkit-details-marker]:hidden"
      )}
    >
      <summary className="group flex cursor-pointer items-center gap-2 px-3 py-2 text-sm hover:bg-muted/40">
        <ChevronDown
          size={14}
          className="text-muted-foreground transition-transform group-open:rotate-0 -rotate-90"
          aria-hidden
        />
        <PrCheckStatusIcon
          status={headerStatus}
          conclusion={group.worstConclusion}
        />
        <span className="font-medium text-foreground">{group.appName}</span>
        <span className="text-xs text-muted-foreground">
          {group.summary.success}/{group.summary.total} passing
          {group.summary.failure > 0
            ? ` · ${group.summary.failure} failing`
            : ""}
          {group.summary.pending > 0
            ? ` · ${group.summary.pending} running`
            : ""}
          {group.summary.neutral > 0
            ? ` · ${group.summary.neutral} neutral`
            : ""}
        </span>
      </summary>
      <div className="border-t border-border">
        {group.runs.map((run) => (
          <PrCheckRow key={run.id} run={run} />
        ))}
      </div>
    </details>
  );
}
