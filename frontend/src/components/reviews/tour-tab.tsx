"use client";

/**
 * Tour: the narrative's ordered walkthrough (LIVE-CONTRACT A7.1). One step
 * per behavior change it covers, with the claims a reader should check and
 * the files in reading order. Shown only when the narrative has a tour.
 * Every string is untrusted model output, rendered as plain text.
 */
import type { ReviewPanelResponse } from "@/lib/api/reviews";
import { narrativeView, tourSteps } from "@/lib/reviews/narrative";
import { Button } from "@/components/ui/button";

import { FileList, GeneratedByline, RiskBadge } from "./narrative-panels";

export function TourTab({
  panel,
  onScopeChange,
}: {
  panel: ReviewPanelResponse;
  onScopeChange?: (changeId: string) => void;
}) {
  const view = narrativeView(panel);
  if (view.kind !== "ready") {
    return (
      <p className="rounded-lg border px-4 py-3 text-sm text-muted-foreground" data-testid="review-tour-empty">
        {view.kind === "pending" ? "Summary in progress" : "Summary unavailable"}
      </p>
    );
  }
  const steps = tourSteps(view.narrative);
  return (
    <section aria-labelledby="review-tour-heading" className="space-y-4" data-testid="review-tour">
      <div className="space-y-1.5">
        <h2 id="review-tour-heading" className="text-sm">
          Tour
        </h2>
        <GeneratedByline view={view} />
      </div>
      <ol className="space-y-3">
        {steps.map((step) => (
          <li
            key={step.index}
            className="flex gap-3 rounded-lg border p-4"
            data-testid={`review-tour-step-${step.index + 1}`}
          >
            <span
              className="flex size-6 shrink-0 items-center justify-center rounded-full border font-mono text-xs tabular-nums"
              aria-hidden
            >
              {step.index + 1}
            </span>
            <div className="min-w-0 flex-1 space-y-2">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <h3 className="min-w-0 flex-1 text-sm font-medium">
                  <span className="sr-only">{`Step ${step.index + 1}: `}</span>
                  {step.change?.headline ?? "Behavior change"}
                </h3>
                {step.change ? <RiskBadge level={step.change.risk} /> : null}
              </div>
              <ul className="list-disc space-y-1 pl-5 text-sm">
                {step.claims.map((claim, i) => (
                  <li key={i}>{claim}</li>
                ))}
              </ul>
              <div className="flex flex-wrap items-end justify-between gap-2">
                <FileList files={step.files} testFiles={step.change?.test_files} ordered />
                {step.change && onScopeChange ? (
                  <Button
                    variant="ghost"
                    size="xs"
                    onClick={() => onScopeChange(step.change!.id)}
                    data-testid={`review-tour-scope-${step.index + 1}`}
                  >
                    View these files in Code
                  </Button>
                ) : null}
              </div>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
