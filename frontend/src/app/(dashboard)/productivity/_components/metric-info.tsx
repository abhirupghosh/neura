"use client";

import { useId, useState } from "react";
import { Popover as PopoverPrimitive } from "@base-ui/react/popover";
import { Info } from "lucide-react";

interface Props {
  label: string;
  description?: string;
  /** Wrap long labels (cards) instead of truncating them (table rows). */
  wrap?: boolean;
}

/**
 * Label with a small (i) that reveals the metric definition.
 *
 * A popover, not a tooltip: a Base UI tooltip closes when its trigger is
 * pressed and never opens on touch, so clicking or tapping the (i) (the
 * natural gesture for an info icon) showed nothing. The popover opens on
 * hover, on keyboard focus, and on click/tap, and closes on leave, blur,
 * outside press or Escape.
 */
export function MetricInfo({ label, description, wrap = false }: Props) {
  const [open, setOpen] = useState(false);
  const descriptionId = useId();
  if (!description) return <span>{label}</span>;
  return (
    // `max-w-full` bounds the inline-flex box by its container, so the
    // label truncates (or wraps) instead of pushing the (i) out of a
    // narrow card on a phone.
    <span className="inline-flex max-w-full min-w-0 items-center gap-1">
      <span className={wrap ? "min-w-0 [text-wrap:pretty]" : "truncate"}>{label}</span>
      <span id={descriptionId} className="sr-only">
        {description}
      </span>
      <PopoverPrimitive.Root open={open} onOpenChange={setOpen}>
        <PopoverPrimitive.Trigger
          openOnHover
          delay={150}
          aria-label={`About ${label}`}
          aria-describedby={descriptionId}
          data-slot="metric-info-trigger"
          // Keyboard focus shows the definition; pointer focus is handled
          // by hover / press so a click does not open-then-toggle-closed.
          onFocus={(e) => {
            if (e.currentTarget.matches(":focus-visible")) setOpen(true);
          }}
          onBlur={() => setOpen(false)}
          className="inline-flex size-5 shrink-0 cursor-help items-center justify-center rounded text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Info aria-hidden className="size-3.5" />
        </PopoverPrimitive.Trigger>
        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Positioner side="top" sideOffset={4} className="isolate z-50">
            <PopoverPrimitive.Popup
              data-slot="metric-info-content"
              initialFocus={false}
              finalFocus={false}
              className="z-50 w-fit max-w-64 rounded-md bg-foreground px-3 py-1.5 text-xs text-background shadow-md outline-none"
            >
              {description}
            </PopoverPrimitive.Popup>
          </PopoverPrimitive.Positioner>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
    </span>
  );
}
