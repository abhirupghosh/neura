/**
 * Touch-friendly up/down reorder arrows for the four junction lists
 * (``section_components``, ``screen_sections``, ``flow_pages``,
 * ``flow_flows``).
 *
 * Phase 12 shipped HTML5 native drag-and-drop on those rows. Native
 * drag does not fire on touch devices (mobile Safari, Chrome on
 * Android), so this component fills the gap with explicit buttons.
 *
 * Behavior:
 *   - 44×44 minimum tap target (``min-h-11 min-w-11``).
 *   - Disabled on the first row (Up) / last row (Down) — disabled
 *     buttons are removed from the tab order via ``tabIndex={-1}`` and
 *     get reduced contrast.
 *   - Both buttons call the same ``moveBy(id, delta)`` helper as the
 *     keyboard shortcut, which in turn fires the same reorder POST as
 *     drag-and-drop. The list-level optimistic / rollback contract
 *     stays identical.
 *   - On desktop (``md`` and up) the buttons fade in only on row hover
 *     or focus so they don't clutter wide layouts. On phones / tablets
 *     they are always visible.
 *
 * Tests: see each list's ``__tests__/`` file. The buttons are
 * data-testid'd as ``move-up-{id}`` and ``move-down-{id}`` for stable
 * targeting from component tests and the mobile E2E spec.
 */
"use client";

import { ChevronDown, ChevronUp } from "lucide-react";

interface JunctionReorderArrowsProps {
  /** The junction row id this pair of arrows controls. */
  id: string;
  /** Human-readable name for the aria-label (e.g. component name). */
  itemName: string;
  /** True when this is the first row in the list — disables "up". */
  isFirst: boolean;
  /** True when this is the last row in the list — disables "down". */
  isLast: boolean;
  /** Called with ``-1`` for up, ``+1`` for down. */
  onMove: (delta: -1 | 1) => void;
}

export function JunctionReorderArrows({
  id,
  itemName,
  isFirst,
  isLast,
  onMove,
}: JunctionReorderArrowsProps) {
  return (
    <div
      className="flex items-center gap-0.5 md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100"
      data-testid={`reorder-arrows-${id}`}
    >
      <button
        type="button"
        aria-label={`Move ${itemName} up`}
        data-testid={`move-up-${id}`}
        disabled={isFirst}
        tabIndex={isFirst ? -1 : 0}
        onClick={() => onMove(-1)}
        className="inline-flex min-h-11 min-w-11 items-center justify-center rounded text-muted-foreground hover:bg-muted/40 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-muted-foreground"
      >
        <ChevronUp className="h-4 w-4" />
      </button>
      <button
        type="button"
        aria-label={`Move ${itemName} down`}
        data-testid={`move-down-${id}`}
        disabled={isLast}
        tabIndex={isLast ? -1 : 0}
        onClick={() => onMove(1)}
        className="inline-flex min-h-11 min-w-11 items-center justify-center rounded text-muted-foreground hover:bg-muted/40 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-muted-foreground"
      >
        <ChevronDown className="h-4 w-4" />
      </button>
    </div>
  );
}

/**
 * Shared keydown handler for Ctrl/Cmd + Arrow Up/Down reorder.
 *
 * Attach to the row's ``onKeyDown``. Returns true if the event was
 * consumed (caller should call ``preventDefault`` / ``stopPropagation``).
 *
 * We bind to Ctrl OR Meta so the shortcut works on both Windows/Linux
 * (Ctrl) and macOS (Cmd). Plain ArrowUp / ArrowDown without a modifier
 * is intentionally left alone — those are the standard text-cursor
 * controls inside the slot / notes inputs that live in the same row.
 */
export function handleReorderKeydown(
  e: React.KeyboardEvent,
  onMove: (delta: -1 | 1) => boolean,
): void {
  if (!(e.ctrlKey || e.metaKey)) return;
  if (e.key === "ArrowUp") {
    if (onMove(-1)) {
      e.preventDefault();
      e.stopPropagation();
    }
  } else if (e.key === "ArrowDown") {
    if (onMove(1)) {
      e.preventDefault();
      e.stopPropagation();
    }
  }
}
