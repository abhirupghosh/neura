"use client";

/**
 * Overview: the merge verdict first (one line of reason, one action), the
 * generated PR narrative (risk, behavior changes, diagram; LIVE-CONTRACT
 * A7.1), the reviewer's summary, then every issue as master/detail. The
 * verdict and issues render whether or not a narrative exists.
 *
 * Extension point: the investigation trail renders between the verdict and
 * the issues once the reviewer contract carries it (a later slice).
 */
import { useState } from "react";
import { ChevronRight, PartyPopper } from "lucide-react";

import { cn } from "@/lib/utils";
import type { ReviewPanelFinding, ReviewPanelResponse } from "@/lib/api/reviews";
import { findingLocation, fixPromptForFinding, fixPromptForFindings } from "@/lib/reviews/fix-prompt";
import { isUnresolved, severityRank, type Verdict } from "@/lib/reviews/verdict";

import { CopyFixButton } from "./copy-fix-button";
import { FindingReport } from "./finding-report";
import { ReviewMarkdown } from "./markdown";
import { NarrativeBoundary } from "./narrative-boundary";
import { NarrativePanels } from "./narrative-panels";
import { SecurityShield, SeverityChip, VerdictIcon, verdictTextClass } from "./review-glyphs";

export function sortFindings(findings: ReviewPanelFinding[]): ReviewPanelFinding[] {
  return [...findings].sort(
    (a, b) =>
      severityRank(a.severity) - severityRank(b.severity) ||
      a.path.localeCompare(b.path) ||
      a.start_line - b.start_line
  );
}

export function OverviewTab({
  panel,
  verdict,
  pr,
  selectedId,
  onSelect,
  onViewInDiff,
  onScopeChange,
}: {
  panel: ReviewPanelResponse;
  verdict: Verdict;
  pr: { repo: string; number: number };
  selectedId: string | null;
  onSelect: (findingId: string) => void;
  onViewInDiff: (finding: ReviewPanelFinding) => void;
  /** Opens the Code tab scoped to one behavior change's files. */
  onScopeChange?: (changeId: string) => void;
}) {
  const unresolved = sortFindings(panel.findings.filter(isUnresolved));
  const resolved = sortFindings(panel.findings.filter((f) => !isUnresolved(f)));
  return (
    <div className="space-y-8">
      <MergeStatus
        verdict={verdict}
        panel={panel}
        unresolved={unresolved}
        pr={pr}
        onViewInDiff={onViewInDiff}
      />
      <NarrativeBoundary resetKey={panel.narrative}>
        <NarrativePanels panel={panel} onScopeChange={onScopeChange} />
      </NarrativeBoundary>
      {panel.run?.summary_md ? (
        <section aria-labelledby="review-summary-heading">
          <h2 id="review-summary-heading" className="text-sm">
            Review summary
          </h2>
          <div className="mt-2 rounded-lg border p-4">
            <ReviewMarkdown>{panel.run.summary_md}</ReviewMarkdown>
          </div>
        </section>
      ) : null}
      <IssuesPanel
        unresolved={unresolved}
        resolved={resolved}
        pr={pr}
        selectedId={selectedId}
        onSelect={onSelect}
        onViewInDiff={onViewInDiff}
      />
    </div>
  );
}

function MergeStatus({
  verdict,
  panel,
  unresolved,
  pr,
  onViewInDiff,
}: {
  verdict: Verdict;
  panel: ReviewPanelResponse;
  unresolved: ReviewPanelFinding[];
  pr: { repo: string; number: number };
  onViewInDiff: (finding: ReviewPanelFinding) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const blocking = unresolved.filter((f) => f.blocking).length;
  const toFix = blocking > 0 ? blocking : unresolved.length;
  const reviews = panel.review_count ?? 0;
  const tone =
    verdict.kind === "blocked"
      ? "border-surface-error-border"
      : verdict.kind === "ready"
        ? "border-surface-success-border"
        : "border-border";
  return (
    <section aria-labelledby="merge-status-heading" data-testid="review-merge-status-card">
      <h2 id="merge-status-heading" className="flex items-center gap-2 text-base">
        <span>Merge status:</span>
        <span className={cn("inline-flex items-center gap-1.5", verdictTextClass(verdict.kind))}>
          <VerdictIcon kind={verdict.kind} />
          {verdict.label}
        </span>
      </h2>
      <div className={cn("mt-3 overflow-hidden rounded-lg border", tone)}>
        <div
          className={cn(
            "flex flex-wrap items-center justify-between gap-3 px-4 py-3",
            verdict.kind === "blocked" && "bg-surface-error",
            verdict.kind === "ready" && "bg-surface-success"
          )}
        >
          <p className="text-sm font-medium" data-testid="review-verdict-headline">
            {verdict.kind === "blocked"
              ? toFix > 0
                ? `${toFix} ${toFix === 1 ? "issue" : "issues"} to fix`
                : "Confidence is below the merge bar"
              : verdict.kind === "ready"
                ? `Ready to merge · ${reviews} ${reviews === 1 ? "review" : "reviews"} · ${unresolved.length} open ${unresolved.length === 1 ? "issue" : "issues"}`
                : verdict.kind === "reviewing"
                  ? "Review in progress"
                  : verdict.kind === "stale"
                    ? "New commits since the last review"
                    : "This pull request has no finished review"}
            {verdict.kind === "ready" ? (
              <PartyPopper
                className="ml-2 inline size-4 text-surface-success-foreground feel-fade-in-up"
                aria-hidden
              />
            ) : null}
          </p>
          {unresolved.length > 0 ? (
            <CopyFixButton
              label="Fix in agent"
              count={unresolved.length}
              shortcut="F"
              variant="default"
              size="sm"
              prompt={fixPromptForFindings(unresolved, pr)}
              testId="review-fix-all"
            />
          ) : null}
        </div>
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          disabled={unresolved.length === 0}
          className="flex w-full items-center gap-2 border-t px-4 py-2.5 text-left text-sm hover:bg-bg-hover disabled:cursor-default disabled:hover:bg-transparent"
          data-testid="review-verdict-reason"
        >
          <VerdictIcon kind={verdict.kind} className="size-3.5" />
          <span className="font-medium">Review</span>
          <span className="min-w-0 flex-1 truncate text-muted-foreground">{verdict.reason}</span>
          {unresolved.length > 0 ? (
            <ChevronRight
              className={cn("size-4 text-muted-foreground transition-transform", expanded && "rotate-90")}
              aria-hidden
            />
          ) : null}
        </button>
        {expanded ? (
          <ul className="border-t" data-testid="review-open-issue-list">
            {unresolved.map((f) => (
              <li key={f.id} className="flex items-center gap-2 border-b px-4 py-2 text-sm last:border-b-0">
                <SeverityChip severity={f.severity} />
                <SecurityShield category={f.category} />
                <span className="min-w-0 truncate">{f.title}</span>
                <button
                  type="button"
                  onClick={() => onViewInDiff(f)}
                  className="min-w-0 truncate rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground hover:text-foreground"
                  title={`Open ${findingLocation(f)} in the Code tab`}
                >
                  {findingLocation(f)}
                </button>
                <span className="ml-auto shrink-0">
                  <CopyFixButton
                    label="Fix in agent"
                    variant="ghost"
                    prompt={fixPromptForFinding(f, pr)}
                  />
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        {panel.run?.status_reason && verdict.kind !== "reviewing" ? (
          <p className="border-t px-4 py-2 text-xs text-muted-foreground">
            Latest run: {panel.run.status} ({panel.run.status_reason})
          </p>
        ) : null}
      </div>
    </section>
  );
}

function IssuesPanel({
  unresolved,
  resolved,
  pr,
  selectedId,
  onSelect,
  onViewInDiff,
}: {
  unresolved: ReviewPanelFinding[];
  resolved: ReviewPanelFinding[];
  pr: { repo: string; number: number };
  selectedId: string | null;
  onSelect: (findingId: string) => void;
  onViewInDiff: (finding: ReviewPanelFinding) => void;
}) {
  const inResolved = resolved.some((f) => f.id === selectedId);
  const [tabChoice, setTabChoice] = useState<"unresolved" | "resolved" | null>(null);
  const tab = tabChoice ?? (inResolved ? "resolved" : "unresolved");
  const list = tab === "unresolved" ? unresolved : resolved;
  const selected = list.find((f) => f.id === selectedId) ?? list[0] ?? null;
  return (
    <section aria-labelledby="review-issues-heading">
      <h2 id="review-issues-heading" className="text-sm">
        Issues
      </h2>
      <div className="mt-2 overflow-hidden rounded-lg border">
        <div className="flex border-b" role="tablist" aria-label="Issue state">
          {(
            [
              ["unresolved", "Unresolved", unresolved.length],
              ["resolved", "Resolved", resolved.length],
            ] as const
          ).map(([value, label, count]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={tab === value}
              onClick={() => setTabChoice(value)}
              data-testid={`review-issues-tab-${value}`}
              className={cn(
                "relative px-4 py-2 text-sm hover:bg-bg-hover",
                tab === value
                  ? "font-medium after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-foreground"
                  : "text-muted-foreground"
              )}
            >
              {label} <span className="font-mono text-xs tabular-nums">{count}</span>
            </button>
          ))}
        </div>
        {list.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-muted-foreground">
            {tab === "unresolved" ? "No open issues." : "Nothing resolved yet."}
          </p>
        ) : (
          <div className="grid min-h-[16rem] min-w-0 max-w-full md:grid-cols-[minmax(0,16rem)_minmax(0,1fr)]">
            <ul className="border-b md:border-r md:border-b-0" aria-label={`${tab} issues`}>
              {list.map((f) => (
                <li key={f.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(f.id)}
                    aria-current={selected?.id === f.id ? "true" : undefined}
                    data-testid={`review-issue-${f.id}`}
                    className={cn(
                      "flex w-full items-center gap-1.5 px-3 py-2 text-left text-sm hover:bg-bg-hover",
                      selected?.id === f.id && "bg-bg-selected/60"
                    )}
                  >
                    <SeverityChip severity={f.severity} />
                    <SecurityShield category={f.category} />
                    <span className="min-w-0 truncate">{f.title}</span>
                  </button>
                </li>
              ))}
            </ul>
            <div className="min-w-0 max-w-full overflow-hidden p-4">
              {selected ? (
                <FindingReport finding={selected} pr={pr} onViewInDiff={() => onViewInDiff(selected)} />
              ) : null}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
