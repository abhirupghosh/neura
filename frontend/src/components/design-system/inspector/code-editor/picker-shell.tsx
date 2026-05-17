"use client";

/**
 * Shared popover/bottom-sheet shell for the Phase 13 token pickers
 * (Phase 17 / NEURA-530).
 *
 * On ``md+`` viewports the picker renders as an absolutely-positioned
 * popover anchored to the trigger button — the exact behaviour the
 * five pickers shipped with in Phase 13. On ``<md`` viewports the same
 * content body renders inside a bottom ``<Sheet>`` so popovers never
 * overflow a 375px iPhone SE viewport and tap targets get full-screen
 * breathing room.
 *
 * The pickers compose two children: ``trigger`` and ``body``. The shell
 * owns the open state and the breakpoint detection — pickers just
 * supply their UI.
 */

import type { ReactNode } from "react";

import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { useIsMobile } from "@/lib/utils/use-media-query";
import { cn } from "@/lib/utils";

export interface TokenPickerShellProps {
  /** Open state owned by the picker — we render both surfaces conditionally. */
  open: boolean;
  onOpenChange: (next: boolean) => void;
  /** Trigger button rendered by the picker (always inline). */
  trigger: ReactNode;
  /** Picker body — search input, list, custom escape hatch. */
  body: ReactNode;
  /** Title text shown on the bottom sheet. */
  title: string;
  /** Optional width class for the desktop popover (defaults to ``w-72``). */
  popoverWidthClass?: string;
  /** Optional ``data-testid`` for the desktop popover wrapper. */
  popoverTestId?: string;
}

export function TokenPickerShell({
  open,
  onOpenChange,
  trigger,
  body,
  title,
  popoverWidthClass = "w-72",
  popoverTestId,
}: TokenPickerShellProps) {
  const isMobile = useIsMobile();

  // On mobile we render the trigger inline (it triggers the Sheet) and
  // pipe the body through a bottom sheet. On desktop we keep the
  // Phase 13 popover semantics.
  if (isMobile) {
    return (
      <>
        {trigger}
        <Sheet open={open} onOpenChange={onOpenChange}>
          <SheetContent
            side="bottom"
            // Cap at 85vh so the keyboard has room and the user can
            // still see the trigger / page context above.
            className="max-h-[85vh] w-full overflow-y-auto rounded-t-xl border bg-popover p-3"
            data-testid={
              popoverTestId ? `${popoverTestId}-mobile` : undefined
            }
          >
            <SheetHeader className="p-0 pb-2">
              <SheetTitle className="text-sm">{title}</SheetTitle>
            </SheetHeader>
            <div className="flex flex-col gap-2">{body}</div>
          </SheetContent>
        </Sheet>
      </>
    );
  }

  return (
    <div className="relative">
      {trigger}
      {open ? (
        <div
          className={cn(
            "absolute left-0 top-9 z-20 rounded-md border bg-popover p-2 shadow-md",
            popoverWidthClass,
          )}
          data-testid={popoverTestId}
        >
          {body}
        </div>
      ) : null}
    </div>
  );
}
