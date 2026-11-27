"use client";

/**
 * Keyboard shortcut sheet. The inbox opens it with `?`.
 */
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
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
              <h3 className="font-mono text-2xs tracking-wide text-muted-foreground uppercase">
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
