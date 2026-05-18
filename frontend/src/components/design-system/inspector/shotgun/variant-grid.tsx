/**
 * Grid layout for shotgun variants. Pinterest-style CSS-column masonry
 * (NEURA-546). Hands each card the matching feedback slice from
 * ``feedback_by_prototype`` and mounts a single shared
 * <ShotgunLightbox> so clicking any card image opens the full-size
 * viewer.
 */
"use client";

import { useCallback, useMemo, useState } from "react";

import type { PrototypeRunWithVariants } from "@/lib/design-system/types";
import { ShotgunLightbox } from "../../shotgun/shotgun-lightbox";
import { VariantCard } from "./variant-card";

interface VariantGridProps {
  run: PrototypeRunWithVariants;
}

export function VariantGrid({ run }: VariantGridProps) {
  const variants = useMemo(
    () =>
      [...(run.variants ?? [])].sort((a, b) => {
        const ai = a.variant_index ?? 999;
        const bi = b.variant_index ?? 999;
        return ai - bi;
      }),
    [run.variants],
  );

  const [activeId, setActiveId] = useState<string | null>(null);
  const onExpand = useCallback((id: string) => setActiveId(id), []);

  const canonicalId = useMemo(
    () => variants.find((v) => v.is_live_rendition)?.id ?? null,
    [variants],
  );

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
    <>
      {/*
       * NEURA-546: Pinterest-style masonry — replaces the previous
       * 1/2 column CSS grid (NEURA-535) with CSS multi-column so cards
       * keep their natural aspect ratio. ``break-inside-avoid`` keeps
       * a card from being split across columns, ``mb-4`` re-introduces
       * the inter-row gap that ``gap-*`` cannot provide for columns.
       *
       * The grid still mounts inside the 360px Inspector right rail —
       * the previous NEURA-535 horizontal-scroll regression came from
       * each card's min-content width (~180px). Cards retain
       * ``flex-wrap`` on their controls row, so a single column is safe;
       * we only go 2-up at ``lg`` and 3-up at ``2xl`` rails (rare).
       */}
      <div
        className="columns-1 gap-4 [&>*]:mb-4 [&>*]:break-inside-avoid lg:columns-2 2xl:columns-3"
        data-testid="shotgun-variant-grid"
      >
        {variants.map((variant) => (
          <VariantCard
            key={variant.id}
            variant={variant}
            runId={run.id}
            feedback={run.feedback_by_prototype[variant.id] ?? []}
            onExpand={onExpand}
          />
        ))}
      </div>
      <ShotgunLightbox
        variants={variants}
        activeId={activeId}
        onActiveIdChange={setActiveId}
        runId={run.id}
        feedbackByPrototype={run.feedback_by_prototype}
        isCanonical={activeId != null && activeId === canonicalId}
      />
    </>
  );
}
