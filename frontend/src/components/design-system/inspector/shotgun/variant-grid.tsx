/**
 * Grid layout for shotgun variants. Responsive 2-3 columns. Hands each
 * card the matching feedback slice from ``feedback_by_prototype``.
 */
"use client";

import type { PrototypeRunWithVariants } from "@/lib/design-system/types";
import { VariantCard } from "./variant-card";

interface VariantGridProps {
  run: PrototypeRunWithVariants;
}

export function VariantGrid({ run }: VariantGridProps) {
  const variants = [...(run.variants ?? [])].sort((a, b) => {
    const ai = a.variant_index ?? 999;
    const bi = b.variant_index ?? 999;
    return ai - bi;
  });

  if (variants.length === 0) {
    return (
      <div
        className="rounded-md border border-dashed bg-muted/30 p-4 text-xs text-muted-foreground"
        data-testid="shotgun-variant-grid-empty"
      >
        No variants yet — the engine is still working on this run.
      </div>
    );
  }

  return (
    /*
     * NEURA-535: previously ``sm:grid-cols-2 lg:grid-cols-3``. The
     * VariantGrid mounts inside the 360px Inspector right rail, where
     * each variant card has a ~180px ``min-content`` width (icon
     * buttons + counts + "rank" label + ``w-12`` numeric input on one
     * row). Three columns of that into 360px forces the rail
     * (and therefore the whole page) into horizontal scroll. Stay at
     * 1 column up to ``xl`` and only go 2-up on ``xl`` rails — the
     * side-by-side variant comparison experience lives on the
     * full-canvas main-stage route (NEURA-534), not the tab pane.
     */
    <div
      className="grid grid-cols-1 gap-3 xl:grid-cols-2"
      data-testid="shotgun-variant-grid"
    >
      {variants.map((variant) => (
        <VariantCard
          key={variant.id}
          variant={variant}
          runId={run.id}
          feedback={run.feedback_by_prototype[variant.id] ?? []}
        />
      ))}
    </div>
  );
}
