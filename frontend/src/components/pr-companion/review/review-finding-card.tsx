"use client";

import { ChevronDown, ExternalLink } from "lucide-react";

import type { ReviewPanelFinding } from "@/lib/api/reviews";

import { ReviewBadge } from "./review-badge";
import {
  lineRange,
  severityTone,
  shortSha,
  statusLabel,
  statusSourceLabel,
  statusTone,
} from "./review-format";
import { ReviewFindingTimeline } from "./review-finding-timeline";

/**
 * One finding: severity, status (with who set it), location, a link to the
 * inline GitHub comment, the explanation, and the event history.
 * Text from the review is rendered as plain text, never as HTML.
 */
export function ReviewFindingCard({ finding }: { finding: ReviewPanelFinding }) {
  const source = statusSourceLabel(finding.status_source);
  return (
    <li
      data-testid={`review-finding-${finding.fingerprint}`}
      className="rounded-md border p-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <ReviewBadge tone={severityTone(finding.severity)}>{finding.severity}</ReviewBadge>
        <ReviewBadge tone={statusTone(finding.status)} testId="review-finding-status">
          {statusLabel(finding.status)}
        </ReviewBadge>
        {finding.disputed_by_human ? (
          <ReviewBadge tone="warning">Disputed by a human</ReviewBadge>
        ) : null}
        <span className="min-w-0 flex-1 text-sm font-medium">{finding.title}</span>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <code className="truncate">
          {finding.path}:{lineRange(finding.start_line, finding.end_line)}
        </code>
        {finding.category ? <span>{finding.category}</span> : null}
        {source ? <span>status via {source}</span> : null}
        {finding.resolved_by_bot_sha ? (
          <span data-testid="review-finding-fixed-in">
            Fixed in <code>{shortSha(finding.resolved_by_bot_sha)}</code>
          </span>
        ) : null}
        <code title="fingerprint">{finding.fingerprint}</code>
        {finding.github_comment_url ? (
          <a
            href={finding.github_comment_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-primary hover:underline"
          >
            Thread on GitHub <ExternalLink className="h-3 w-3" aria-hidden />
          </a>
        ) : null}
      </div>
      {finding.status_reason ? (
        <p className="mt-1 text-xs text-muted-foreground">Reason: {finding.status_reason}</p>
      ) : null}
      <details className="group mt-2" open={!finding.explanation_is_fallback}>
        <summary className="flex cursor-pointer list-none items-center gap-1 text-xs font-medium">
          <ChevronDown
            className="h-3 w-3 transition-transform group-open:rotate-180"
            aria-hidden
          />
          {finding.explanation_is_fallback ? "Finding detail" : "Explanation"}
        </summary>
        <div
          data-testid="review-finding-explanation"
          className="mt-1 whitespace-pre-wrap break-words rounded bg-muted/50 p-2 text-sm"
        >
          {finding.explanation_md}
        </div>
      </details>
      {finding.events.length > 0 ? <ReviewFindingTimeline events={finding.events} /> : null}
    </li>
  );
}
