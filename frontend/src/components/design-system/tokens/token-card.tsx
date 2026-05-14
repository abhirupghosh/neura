"use client";

import { ArrowUpRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { BlockStatus, Token } from "@/lib/design-system/types";

import type { FamilyMeta } from "./family-constants";
import { TokenPreview } from "./token-renderers";

interface TokenCardProps {
  token: Token;
  meta: FamilyMeta;
  /** Click handler that opens the details drawer. */
  onSelect: (token: Token) => void;
}

const STATUS_COLORS: Record<BlockStatus, string> = {
  draft: "bg-amber-500/10 text-amber-600 border-amber-500/30",
  proposed: "bg-sky-500/10 text-sky-600 border-sky-500/30",
  approved: "bg-emerald-500/10 text-emerald-600 border-emerald-500/30",
  rejected: "bg-rose-500/10 text-rose-600 border-rose-500/30",
  deprecated: "bg-muted text-muted-foreground border-muted-foreground/30",
};

/**
 * Generic per-token card. Renders the family-specific preview at the top,
 * the token name + description below, and a status pill in the corner.
 * Clicking anywhere on the card opens the details drawer.
 */
export function TokenCard({ token, meta, onSelect }: TokenCardProps) {
  return (
    <button
      type="button"
      onClick={() => onSelect(token)}
      data-testid={`token-card-${token.family}-${token.name}`}
      className={cn(
        "group flex flex-col gap-3 rounded-lg border bg-card/70 p-4 text-left",
        "transition-all hover:border-foreground/40 hover:bg-card hover:shadow-md",
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      )}
    >
      <TokenPreview token={token} size="md" />

      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <div className="truncate font-mono text-sm font-medium">
              {token.name}
            </div>
            <ArrowUpRight
              className="h-3 w-3 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100"
              aria-hidden
            />
          </div>
          <div className="mt-0.5 truncate text-[11px] text-muted-foreground">
            {token.description ?? meta.blurb}
          </div>
        </div>
        <Badge
          variant="outline"
          className={cn(
            "shrink-0 px-1.5 py-0 text-[10px] uppercase tracking-wider",
            STATUS_COLORS[token.status] ?? STATUS_COLORS.draft,
          )}
        >
          {token.status}
        </Badge>
      </div>
    </button>
  );
}
