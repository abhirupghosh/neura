"use client";

import { ArrowUpRight } from "lucide-react";

import type { ReviewExampleItem } from "@/lib/api/productivity";

import { truncate } from "../format";
import { Chip, ExampleCard, when } from "./example-parts";
import { CAUSE_LABELS, humanLabel, UNATTRIBUTED_LABELS } from "./insight-meta";

interface Props {
  item: ReviewExampleItem;
}

/**
 * A review comment beside the prompt that started the work, so the gap
 * between what was asked and what the reviewer wanted is visible.
 */
export function ReviewExample({ item }: Props) {
  const p = item.preventable_p;
  const prevent =
    typeof p === "number" && Number.isFinite(p) ? `${Math.round(p * 100)}% likely preventable` : null;
  const prTitle = item.pr.title ? ` ${item.pr.title}` : "";
  const prompt = item.originating_prompt || item.originating_prompt_preview;
  return (
    <ExampleCard testId="review-example">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <a
          href={item.pr.url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex min-w-0 items-center gap-0.5 text-xs text-interactive underline-offset-2 hover:underline"
        >
          <span className="truncate">
            {item.pr.repo}#{item.pr.number}
            {prTitle}
          </span>
          <ArrowUpRight aria-hidden className="size-3 shrink-0" />
        </a>
        <div className="flex flex-wrap items-center gap-1.5">
          {item.ts ? <span className="text-[11px] text-muted-foreground">{when(item.ts)}</span> : null}
          <Chip tone={item.cause === "not_linked" || item.cause === "noise" ? "muted" : "info"}>{humanLabel(CAUSE_LABELS, item.cause)}</Chip>
          {item.unattributed ? (
            <Chip tone="muted" title="Why no session was linked">
              {humanLabel(UNATTRIBUTED_LABELS, item.unattributed)}
            </Chip>
          ) : null}
          {prevent ? <Chip title="Estimated">{prevent}</Chip> : null}
        </div>
      </div>
      <div className="grid min-w-0 grid-cols-1 gap-2 md:grid-cols-2">
        <figure className="min-w-0">
          <figcaption className="mb-1 text-[11px] font-medium text-muted-foreground">
            Reviewer{item.reviewer_kind ? ` (${item.reviewer_kind})` : ""}
            {item.path ? <span className="font-mono font-normal"> · {item.path}</span> : null}
          </figcaption>
          <blockquote className="whitespace-pre-wrap break-words rounded-lg border-l-2 border-border bg-muted/60 p-2.5 text-xs leading-relaxed">
            {truncate(item.body_preview, 600)}
          </blockquote>
        </figure>
        <figure className="min-w-0">
          <figcaption className="mb-1 text-[11px] font-medium text-muted-foreground">
            Your prompt
            {item.originating_prompt_at ? <span className="font-normal"> · {when(item.originating_prompt_at)}</span> : null}
            {item.missing && item.missing !== "none" ? (
              <span className="font-normal"> · missing {humanLabel({}, item.missing).toLowerCase()}</span>
            ) : null}
          </figcaption>
          {prompt ? (
            <>
              <p className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-muted/60 p-2.5 font-mono text-xs leading-relaxed text-foreground/90">
                {prompt}
              </p>
              {item.originating_prompt_truncated ? (
                <p className="mt-1 text-[11px] text-muted-foreground">Truncated: the transcript has the full prompt.</p>
              ) : null}
            </>
          ) : (
            <p className="rounded-lg border border-dashed p-2.5 text-xs text-muted-foreground">
              {item.originating_prompt_note ??
                "No session is linked to this PR, so the originating prompt is unknown."}
            </p>
          )}
        </figure>
      </div>
    </ExampleCard>
  );
}
