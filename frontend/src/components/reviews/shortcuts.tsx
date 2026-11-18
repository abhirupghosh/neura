"use client";

/**
 * Keyboard shortcut sheet (dialog, grouped, keycaps) and the bottom strip.
 * Both read the same `ShortcutGroup` lists so they never drift.
 */
import { X } from "lucide-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import type { ShortcutGroup } from "@/lib/reviews/keyboard";

import { Keycap } from "./review-glyphs";

export function ShortcutKeys({ keys }: { keys: string[] }) {
  return (
    <span className="inline-flex items-center gap-1">
      {keys.map((k) => (
        <Keycap key={k}>{k}</Keycap>
      ))}
    </span>
  );
}

export function ShortcutSheet({
  open,
  onOpenChange,
  groups,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  groups: ShortcutGroup[];
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm" data-testid="review-shortcut-sheet">
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>Press ? at any time to open this list.</DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          {groups.map((group) => (
            <section key={group.title}>
              <h3 className="font-mono text-[11px] tracking-wide text-muted-foreground uppercase">
                {group.title}
              </h3>
              <ul className="mt-1.5 space-y-1.5">
                {group.items.map((item) => (
                  <li key={item.label} className="flex items-center gap-3 text-sm">
                    <span className="w-28 shrink-0">
                      <ShortcutKeys keys={item.keys} />
                    </span>
                    <span>{item.label}</span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Pinned strip of the most used shortcuts; "View all" opens the sheet. */
export function ShortcutStrip({
  items,
  onViewAll,
  onDismiss,
}: {
  items: { keys: string[]; label: string }[];
  onViewAll: () => void;
  onDismiss: () => void;
}) {
  return (
    <div
      className="sticky bottom-0 z-10 -mx-4 -mb-4 mt-auto hidden border-t bg-background/95 px-4 py-2 backdrop-blur md:-mx-6 md:-mb-6 md:flex md:px-6"
      data-testid="review-shortcut-strip"
    >
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="font-mono tracking-wide uppercase">Shortcuts</span>
        {items.map((item) => (
          <span key={item.label} className="inline-flex items-center gap-1.5">
            <ShortcutKeys keys={item.keys} />
            {item.label}
          </span>
        ))}
        <Button variant="link-muted" size="xs" className="px-0" onClick={onViewAll}>
          View all
        </Button>
      </div>
      <Button variant="ghost" size="icon-xs" onClick={onDismiss} aria-label="Hide shortcuts">
        <X aria-hidden />
      </Button>
    </div>
  );
}
