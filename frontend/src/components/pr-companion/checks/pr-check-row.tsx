"use client";

/**
 * Single check-run row inside a check-app group (NEURA-500 phase 8).
 *
 * Renders icon + name + duration + deep links. For checks whose
 * conclusion is failure/timed_out/action_required (or that carry a
 * non-empty ``output.summary``/``output.text``), the row is expandable
 * via native ``<details>`` to reveal the Markdown body inline.
 *
 * Log download is intentionally NOT implemented — see Phase 8 spec.
 * Users follow ``details_url`` for full step logs.
 */

import { ExternalLink } from "lucide-react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { formatCheckDuration } from "@/lib/pr-checks";
import type { PRCheckRun } from "@/lib/api/pr-diff";

import { PrCheckStatusIcon } from "./pr-check-status-icon";

interface PrCheckRowProps {
  run: PRCheckRun;
}

/**
 * Whether the row should auto-expand its details on first render.
 * Failing checks deserve immediate eyeballs; everything else stays
 * collapsed so a sea of passing rows doesn't drown the panel.
 */
function shouldDefaultOpen(run: PRCheckRun): boolean {
  if (run.status !== "completed") return false;
  return (
    run.conclusion === "failure" ||
    run.conclusion === "timed_out" ||
    run.conclusion === "action_required"
  );
}

function hasExpandableBody(run: PRCheckRun): boolean {
  if (!run.output) return false;
  const summary = run.output.summary?.trim();
  const text = run.output.text?.trim();
  return Boolean(summary || text);
}

export function PrCheckRow({ run }: PrCheckRowProps) {
  const duration = formatCheckDuration(run.started_at, run.completed_at);
  const expandable = hasExpandableBody(run);
  const annotationsCount = run.output?.annotations_count ?? 0;
  const defaultOpen = shouldDefaultOpen(run);

  return (
    <details
      data-testid={`pr-check-row-${run.id}`}
      data-state={run.status}
      data-conclusion={run.conclusion ?? "none"}
      open={defaultOpen}
      className={cn(
        "border-t border-border first:border-t-0",
        // Disable the disclosure marker — we draw our own affordances
        "[&>summary]:list-none [&>summary::-webkit-details-marker]:hidden"
      )}
    >
      <summary
        className={cn(
          "flex flex-wrap items-center gap-2 px-3 py-2 text-sm",
          expandable && "cursor-pointer hover:bg-muted/40"
        )}
      >
        <PrCheckStatusIcon status={run.status} conclusion={run.conclusion} />
        <span className="font-medium text-foreground truncate min-w-0">
          {run.name}
        </span>
        {run.output?.title && run.output.title !== run.name ? (
          <span className="text-xs text-muted-foreground truncate min-w-0">
            {run.output.title}
          </span>
        ) : null}
        <span className="ml-auto flex items-center gap-3 text-xs text-muted-foreground">
          {duration ? <span aria-label="Duration">{duration}</span> : null}
          {annotationsCount > 0 && run.output?.annotations_url ? (
            <a
              href={run.html_url}
              target="_blank"
              rel="noopener noreferrer"
              className="underline-offset-2 hover:text-foreground hover:underline"
              onClick={(e) => e.stopPropagation()}
            >
              {annotationsCount} annotation{annotationsCount === 1 ? "" : "s"}
            </a>
          ) : null}
          <a
            href={run.details_url || run.html_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 hover:text-foreground"
            onClick={(e) => e.stopPropagation()}
          >
            Details <ExternalLink size={12} />
          </a>
        </span>
      </summary>
      {expandable ? (
        <div className="px-3 pb-3 pt-1 text-sm">
          {run.output?.summary ? (
            <div className="prose prose-sm dark:prose-invert max-w-none [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_code]:text-[11px]">
              <Streamdown plugins={{ code }} isAnimating={false}>
                {run.output.summary}
              </Streamdown>
            </div>
          ) : null}
          {run.output?.text ? (
            <details className="mt-2 rounded border border-border bg-muted/30 p-2 text-xs">
              <summary className="cursor-pointer text-muted-foreground">
                Full output
              </summary>
              <div className="prose prose-sm dark:prose-invert mt-2 max-w-none [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_code]:text-[11px]">
                <Streamdown plugins={{ code }} isAnimating={false}>
                  {run.output.text}
                </Streamdown>
              </div>
            </details>
          ) : null}
          <div className="mt-2 flex justify-end">
            <Button asChild variant="outline" size="sm">
              <a
                href={run.html_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                View on GitHub <ExternalLink size={12} className="ml-1" />
              </a>
            </Button>
          </div>
        </div>
      ) : null}
    </details>
  );
}
