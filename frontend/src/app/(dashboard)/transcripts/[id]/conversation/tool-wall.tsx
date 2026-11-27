"use client";

import type { ReactNode } from "react";
import { ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";

import { DISCLOSURE_FOCUS } from "./markers";
import type { CollapsedBlock, ConversationToolWall } from "./model";

/**
 * The tool wall: one line for a run of tool cards, thinking, attachments,
 * and plumbing. Expanding renders those rows in place, under the same line.
 */
export function ToolWallRow({
  wall,
  expanded,
  onToggle,
  renderEntry,
}: {
  wall: ConversationToolWall;
  expanded: boolean;
  onToggle: () => void;
  renderEntry: (entry: CollapsedBlock) => ReactNode;
}) {
  return (
    <div data-testid="conversation-tool-wall">
      <button
        type="button"
        className={cn(
          "inline-flex h-11 w-fit min-w-0 items-center gap-1.5 rounded-md border border-foreground/70 bg-card px-2.5 text-left text-sm text-foreground hover:bg-accent md:h-8",
          DISCLOSURE_FOCUS,
        )}
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <ChevronRight
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", expanded && "rotate-90")}
        />
        <span className="truncate">{wall.label}</span>
      </button>
      {expanded ? (
        <div className="mt-1 space-y-2 pl-4">
          {wall.entries.map((entry) => (
            <div key={entry.members[0]?.id ?? wall.id}>{renderEntry(entry)}</div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
