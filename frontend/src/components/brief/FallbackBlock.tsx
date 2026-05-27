"use client";

import { Info } from "lucide-react";

import type { BriefBlockBase, SystemCostCapOrFallbackBlock } from "@/types/automations";

/**
 * Renderer for any block whose ``(kind, version, type)`` triple isn't
 * in the registry. Two cases arrive here:
 *
 * 1. **Deploy-skew unknown block.** The backend emitted a block type
 *    the frontend hasn't shipped a renderer for yet. We surface a
 *    quiet "advanced details" affordance with the raw JSON — not a
 *    broken card.
 * 2. **``system.cost_cap_or_fallback``.** Per project-014 spec
 *    §Open-questions item 8, the strike-2 brief fallback emits a
 *    single block of this type whose ``raw_blocks`` carries the
 *    agent's last-attempt JSON. We render the human-readable
 *    ``reason`` prominently and tuck ``raw_blocks`` into the same
 *    collapsible payload so a curious user can audit what went wrong.
 *
 * The fallback is intentionally restrained: the user is being asked
 * to read past it, not at it.
 */
export function FallbackBlock({ block }: { block: BriefBlockBase }) {
  const isSystemFallback = block.type === "system.cost_cap_or_fallback";
  const sysBlock = isSystemFallback ? (block as SystemCostCapOrFallbackBlock) : null;

  return (
    <div
      data-testid="brief-fallback-block"
      data-block-type={block.type}
      className="rounded-lg border border-dashed border-border bg-muted/30 p-4 text-sm text-muted-foreground"
    >
      <div className="flex items-start gap-2">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        <div className="flex-1">
          {sysBlock ? (
            <>
              <p className="font-medium text-foreground">Brief was truncated</p>
              <p className="mt-1 leading-relaxed">{sysBlock.reason}</p>
            </>
          ) : (
            <>
              <p className="font-medium text-foreground">
                Unrecognized block: <code className="text-xs">{block.type}</code>
              </p>
              <p className="mt-1 leading-relaxed">
                The renderer for this block hasn&apos;t been deployed yet. The raw
                payload is below.
              </p>
            </>
          )}
        </div>
      </div>
      <details className="mt-3 text-xs">
        <summary className="cursor-pointer select-none text-muted-foreground hover:text-foreground">
          {sysBlock?.raw_blocks ? "Show agent's last attempt" : "Show raw payload"}
        </summary>
        <pre className="mt-2 max-h-72 overflow-auto rounded border bg-background p-3 text-[11px] leading-5 text-foreground">
          {JSON.stringify(sysBlock?.raw_blocks ?? block, null, 2)}
        </pre>
      </details>
    </div>
  );
}
