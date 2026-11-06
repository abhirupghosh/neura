"use client";

/**
 * neura-review panel for the PR Companion page (live contract 3.7).
 *
 * Reads `/api/reviews/panel/{owner}/{repo}/{pr}` (read-only) and shows the
 * latest review run, every finding with status, explanation and history, and
 * the worker jobs. Refreshes every 15 s while a job or run is still active.
 * Renders nothing when neura-review has never seen the PR.
 */

import { useMemo } from "react";
import useSWR from "swr";
import { Bot } from "lucide-react";

import { fetchReviewPanel, type ReviewPanelResponse } from "@/lib/api/reviews";

import { ReviewBadge } from "./review-badge";
import { countOpen, formatUsage, hasActiveWork, jobTone, shortSha } from "./review-format";
import { ReviewFindingCard } from "./review-finding-card";

const SECTION_SHELL_CLASS = "rounded-lg border bg-card p-4 text-card-foreground";
const LIVE_REFRESH_MS = 15_000;

interface ReviewPanelProps {
  owner: string;
  repo: string;
  prNumber: number;
}

export function ReviewPanel({ owner, repo, prNumber }: ReviewPanelProps) {
  const key = useMemo(() => ["review-panel", owner, repo, prNumber] as const, [owner, repo, prNumber]);
  const { data, error } = useSWR<ReviewPanelResponse>(
    key,
    () => fetchReviewPanel(owner, repo, prNumber),
    {
      refreshInterval: (latest) =>
        latest && hasActiveWork(latest.jobs, latest.run?.status) ? LIVE_REFRESH_MS : 0,
    }
  );
  if (error || !data) return null;
  return <ReviewPanelView data={data} />;
}

export function ReviewPanelView({ data }: { data: ReviewPanelResponse }) {
  const { run, findings, jobs } = data;
  if (!run && findings.length === 0 && jobs.length === 0) return null;
  const usage = run ? formatUsage(run.usage) : null;
  const open = countOpen(findings);
  return (
    <section
      aria-labelledby="neura-review-heading"
      data-testid="neura-review-panel"
      className={SECTION_SHELL_CLASS}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Bot className="h-4 w-4 text-muted-foreground" aria-hidden />
        <h2 id="neura-review-heading" className="text-sm font-semibold">
          neura-review
        </h2>
        {run ? (
          <>
            <ReviewBadge tone={jobTone(run.status === "completed" ? "succeeded" : run.status)} testId="review-run-status">
              {run.status}
            </ReviewBadge>
            <span className="text-xs text-muted-foreground" data-testid="review-run-score">
              Score {run.score ?? "none"}/5
            </span>
            <span className="text-xs text-muted-foreground">
              at <code>{shortSha(run.head_sha)}</code>
            </span>
          </>
        ) : null}
        <span className="ml-auto text-xs text-muted-foreground" data-testid="review-open-count">
          {open} open of {findings.length}
        </span>
      </div>
      {run ? (
        <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted-foreground">
          {run.runner ? <span>{run.runner}{run.model ? ` (${run.model})` : ""}</span> : null}
          {run.mode ? <span>{run.mode}</span> : null}
          <span>
            {run.files_reviewed}/{run.files_total} files
          </span>
          {usage ? <span data-testid="review-run-usage">{usage}</span> : null}
          {run.status_reason ? <span>reason: {run.status_reason}</span> : null}
        </div>
      ) : null}
      {run?.summary_md ? (
        <p className="mt-2 whitespace-pre-wrap text-sm">{run.summary_md}</p>
      ) : null}

      {findings.length > 0 ? (
        <ul className="mt-3 space-y-2" aria-label="Review findings">
          {findings.map((f) => (
            <ReviewFindingCard key={f.id} finding={f} />
          ))}
        </ul>
      ) : null}

      {jobs.length > 0 ? (
        <details className="mt-3" data-testid="review-jobs">
          <summary className="cursor-pointer text-xs font-medium">
            Jobs ({jobs.length})
          </summary>
          <ul className="mt-1 space-y-1 text-xs">
            {jobs.map((j, i) => (
              <li key={j.id ?? i} className="flex flex-wrap items-center gap-2">
                <ReviewBadge tone={jobTone(j.status)}>{j.status}</ReviewBadge>
                <span className="font-medium">{j.kind}</span>
                {j.head_sha ? <code>{shortSha(j.head_sha)}</code> : null}
                {j.reason ? <span className="text-muted-foreground">{j.reason}</span> : null}
                {j.created_at ? (
                  <span className="text-muted-foreground">
                    {j.created_at.slice(0, 16).replace("T", " ")} UTC
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
