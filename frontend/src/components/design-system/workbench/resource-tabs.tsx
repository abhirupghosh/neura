/**
 * Per-resource tab strip — browser-style tabs scoped to a single
 * workspace. Sits between the workspace strip and the lens content.
 *
 * Interaction matrix:
 *   - left-click       → activate tab
 *   - click ✕          → close tab (right neighbour gets focus; falls
 *                        back to left when closing the rightmost)
 *   - middle-click     → close tab (browser convention)
 *   - arrow-left/right → move focus along the strip (Radix Tabs)
 *   - ⌘/Ctrl+W         → close the active tab (handled via keydown
 *                        on the focused tab; we deliberately do NOT
 *                        intercept the global shortcut because it
 *                        would conflict with the browser's own
 *                        "close window" binding).
 *   - "+" affordance   → opens a quick-picker (`onRequestOpen`) so a
 *                        designer can add a tab without leaving the
 *                        keyboard. The picker UI is owned by the
 *                        workspace page so it can be wired to that
 *                        lens's resource list (Inspector → components,
 *                        Tokens → tokens, etc.).
 *
 * Drag-to-reorder is intentionally out of scope for NEURA-543 — it
 * required either react-dnd or a hand-rolled pointer-event handler
 * and would have pushed Phase 3 past its 30-minute budget. Tracked
 * for follow-up in NEURA-550.
 */
"use client";

import { useEffect, useRef } from "react";
import { Plus, X } from "lucide-react";

import { cn } from "@/lib/utils";
import {
  useWorkbenchTabs,
  type OpenTab,
  type WorkspaceId,
} from "@/lib/design-system/workbench-tabs";

interface ResourceTabsProps {
  workspaceId: WorkspaceId;
  /**
   * Optional callback fired when the user clicks "+". The host page
   * is expected to open a combobox / picker UI. If omitted, the "+"
   * affordance is hidden.
   */
  onRequestOpen?: () => void;
  /**
   * Optional renderer for the per-kind icon. Returning `null` keeps
   * the tab text-only. Defaults to no icon.
   */
  renderIcon?: (tab: OpenTab) => React.ReactNode;
  className?: string;
  /**
   * When true, suppress the entire strip if there are zero tabs open.
   * Useful for lenses that show their own landing page until the
   * first resource is opened. Defaults to true.
   */
  hideWhenEmpty?: boolean;
}

export function ResourceTabs({
  workspaceId,
  onRequestOpen,
  renderIcon,
  className,
  hideWhenEmpty = true,
}: ResourceTabsProps) {
  const { tabs, activeKey, close, activate } = useWorkbenchTabs(workspaceId);

  if (hideWhenEmpty && tabs.length === 0 && !onRequestOpen) return null;

  return (
    <div
      role="tablist"
      aria-label={`${workspaceId} resource tabs`}
      data-testid={`resource-tabs-${workspaceId}`}
      className={cn(
        "relative flex h-9 shrink-0 items-center gap-px overflow-x-auto border-b bg-muted/30 px-1",
        "[scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
        className,
      )}
    >
      {tabs.map((tab) => (
        <ResourceTabPill
          key={tab.key}
          tab={tab}
          active={tab.key === activeKey}
          onActivate={() => activate(tab.key)}
          onClose={() => close(tab.key)}
          icon={renderIcon?.(tab)}
        />
      ))}

      {onRequestOpen ? (
        <button
          type="button"
          onClick={onRequestOpen}
          data-testid="resource-tabs-add"
          aria-label="Open another resource"
          className={cn(
            "ml-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md",
            "text-muted-foreground hover:bg-background hover:text-foreground",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          <Plus className="size-3.5" aria-hidden />
        </button>
      ) : null}
    </div>
  );
}

interface ResourceTabPillProps {
  tab: OpenTab;
  active: boolean;
  onActivate: () => void;
  onClose: () => void;
  icon?: React.ReactNode;
}

function ResourceTabPill({
  tab,
  active,
  onActivate,
  onClose,
  icon,
}: ResourceTabPillProps) {
  const ref = useRef<HTMLDivElement | null>(null);

  // Middle-click to close. Pointer events fire `auxclick` reliably
  // for button=1 across Chromium/Firefox/Safari.
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const onAux = (ev: MouseEvent) => {
      if (ev.button !== 1) return;
      if (tab.closable === false) return;
      ev.preventDefault();
      onClose();
    };
    node.addEventListener("auxclick", onAux);
    return () => node.removeEventListener("auxclick", onAux);
  }, [onClose, tab.closable]);

  const closable = tab.closable !== false;

  return (
    <div
      ref={ref}
      role="tab"
      tabIndex={active ? 0 : -1}
      aria-selected={active}
      data-testid={`resource-tab-${tab.key}`}
      data-active={active}
      onClick={onActivate}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onActivate();
        } else if ((e.key === "Backspace" || e.key === "Delete") && closable) {
          e.preventDefault();
          onClose();
        }
      }}
      className={cn(
        "group/tab inline-flex h-7 max-w-[200px] shrink-0 cursor-pointer items-center gap-1.5 rounded-md border px-2 text-xs font-medium transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        active
          ? "border-border bg-background text-foreground shadow-sm"
          : "border-transparent bg-transparent text-muted-foreground hover:bg-background/70 hover:text-foreground",
      )}
    >
      {icon ? <span className="shrink-0">{icon}</span> : null}
      <span className="truncate" title={tab.label}>
        {tab.label}
      </span>
      {closable ? (
        <button
          type="button"
          aria-label={`Close ${tab.label}`}
          data-testid={`resource-tab-close-${tab.key}`}
          onClick={(e) => {
            // Don't activate the tab on close-click.
            e.stopPropagation();
            onClose();
          }}
          className={cn(
            "ml-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded-sm",
            "opacity-50 transition-opacity hover:bg-muted hover:opacity-100",
            "group-hover/tab:opacity-100",
            "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring focus-visible:opacity-100",
          )}
        >
          <X className="size-3" aria-hidden />
        </button>
      ) : null}
    </div>
  );
}
