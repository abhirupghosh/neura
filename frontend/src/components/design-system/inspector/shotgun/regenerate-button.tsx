/**
 * Bottom-of-grid CTA: roll the current run's feedback into a focus prompt
 * and hand that off to the launch dialog, marked as a child run.
 */
"use client";

import { useMemo, useState } from "react";
import { RotateCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import type {
  BlockCodeKind,
  PrototypeRun,
  PrototypeRunWithVariants,
} from "@/lib/design-system/types";
import { LaunchDialog } from "./launch-dialog";

interface RegenerateButtonProps {
  kind: BlockCodeKind;
  slug: string;
  run: PrototypeRunWithVariants;
  onLaunched: (next: PrototypeRun) => void;
}

/**
 * Build a focus prompt from the current run's feedback:
 *   - sort variants by lowest average rank (top picks)
 *   - inline thumbs-up/down + comments from each variant
 *   - cap at ~600 chars so it stays a reasonable prompt
 */
function rollUpFeedback(run: PrototypeRunWithVariants): string {
  const variants = [...run.variants].sort((a, b) => {
    const av = run.feedback_by_prototype[a.id] ?? [];
    const bv = run.feedback_by_prototype[b.id] ?? [];
    const aRank = avgRank(av);
    const bRank = avgRank(bv);
    return (aRank ?? Infinity) - (bRank ?? Infinity);
  });

  const lines: string[] = [];
  for (const v of variants) {
    const fb = run.feedback_by_prototype[v.id] ?? [];
    if (fb.length === 0) continue;
    const ups = fb.filter((f) => f.vote === "thumbs_up").length;
    const downs = fb.filter((f) => f.vote === "thumbs_down").length;
    const comments = fb
      .map((f) => f.comment?.trim())
      .filter((c): c is string => Boolean(c));
    const parts = [
      `variant #${v.variant_index ?? "?"}:`,
      `+${ups}/-${downs}`,
    ];
    if (comments.length) {
      parts.push(`"${comments.join("; ")}"`);
    }
    lines.push(parts.join(" "));
    if (lines.join("\n").length > 600) break;
  }
  if (lines.length === 0) {
    return "No per-variant feedback yet — keep the strongest aesthetic from the previous run and explore new compositions.";
  }
  return [
    "Iterate on the previous run with this feedback:",
    ...lines,
  ].join("\n");
}

function avgRank(feedback: { rank: number | null }[]): number | null {
  const ranks = feedback
    .map((f) => f.rank)
    .filter((r): r is number => typeof r === "number");
  if (ranks.length === 0) return null;
  return ranks.reduce((a, b) => a + b, 0) / ranks.length;
}

export function RegenerateButton({
  kind,
  slug,
  run,
  onLaunched,
}: RegenerateButtonProps) {
  const [dialogOpen, setDialogOpen] = useState(false);
  const focusPrompt = useMemo(() => rollUpFeedback(run), [run]);

  // Disable until generation completes — otherwise we'd queue a child
  // run on a half-finished parent.
  const disabled = run.status !== "completed";

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => setDialogOpen(true)}
        data-testid="shotgun-regenerate"
      >
        <RotateCw className="mr-1.5 h-3.5 w-3.5" />
        Regenerate with feedback
      </Button>
      <LaunchDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        kind={kind}
        slug={slug}
        parentRunId={run.id}
        initialCount={run.count}
        initialFocusPrompt={focusPrompt}
        onLaunched={onLaunched}
      />
    </>
  );
}
