"use client";

import { useState, type ReactNode } from "react";
import { CircleSlash, EyeOff } from "lucide-react";

/**
 * Shared stub for GitHub-minimized comments. Used by both the inline thread
 * renderer (Phase 5) and the conversation-feed comment card (Phase 6).
 *
 * The body is provided by the caller as `children` so we can reuse the
 * Streamdown renderer they already configure (no need to duplicate markdown
 * plugin wiring here).
 */
export function MinimizedStub({
  reason,
  children,
}: {
  reason: string | null;
  children: ReactNode;
}) {
  const [revealed, setRevealed] = useState(false);
  const humanReason = formatMinimizedReason(reason);
  if (revealed) {
    return (
      <>
        <div className="mb-1 flex items-center gap-1 text-[11px] text-muted-foreground">
          <EyeOff className="size-3" aria-hidden />
          Hidden — {humanReason}.
          <button
            type="button"
            onClick={() => setRevealed(false)}
            className="underline-offset-2 hover:underline"
          >
            Hide again
          </button>
        </div>
        {children}
      </>
    );
  }
  return (
    <div className="flex items-center gap-2 rounded border border-dashed border-muted-foreground/30 bg-muted/30 px-2 py-1.5 text-[11px] text-muted-foreground">
      <CircleSlash className="size-3" aria-hidden />
      <span>Hidden — {humanReason}.</span>
      <button
        type="button"
        onClick={() => setRevealed(true)}
        className="font-medium text-foreground underline-offset-2 hover:underline"
      >
        Show
      </button>
    </div>
  );
}

export function formatMinimizedReason(reason: string | null): string {
  if (!reason) return "hidden";
  switch (reason.toUpperCase()) {
    case "OUTDATED":
      return "outdated";
    case "OFF_TOPIC":
      return "off-topic";
    case "RESOLVED":
      return "resolved";
    case "DUPLICATE":
      return "duplicate";
    case "SPAM":
      return "spam";
    case "ABUSE":
      return "abuse";
    default:
      return reason.toLowerCase().replace(/_/g, " ");
  }
}
