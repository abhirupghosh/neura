/**
 * Workspace tab strip — top-level mode switcher for the design-system
 * workbench. Replaces the left-rail navigation introduced in NEURA-533
 * with a horizontal tablist directly below the global header.
 *
 * Active workspace is derived from the URL (the segment immediately
 * under `/design-system/`). Each trigger is a `<Link>` so middle-click
 * still opens the workspace in a new tab and Cmd+click still preserves
 * the current tab set on the existing page.
 *
 * Uses Radix Tabs primitives indirectly via `data-state`-aware styles —
 * a plain `<Link>`-based tablist is more correct for navigation-driven
 * activation (we don't want Radix to swallow the click and prevent
 * native URL semantics) but we still set `role="tablist"`/`role="tab"`
 * and `aria-selected` for screen readers.
 */
"use client";

import Link from "next/link";
import type { ComponentType } from "react";
import {
  BookOpen,
  GitBranch,
  LayoutGrid,
  Monitor,
  MousePointerClick,
  Palette,
  Table2,
  Workflow,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { WorkspaceId } from "@/lib/design-system/workbench-tabs";

interface WorkspaceTabsProps {
  activeWorkspace: WorkspaceId | null;
  className?: string;
  /** Render compact (icon-only or smaller) variant — used on tablet. */
  variant?: "default" | "compact";
}

interface Entry {
  id: WorkspaceId;
  href: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

/**
 * The strip lists ONLY real `/design-system/<workspace>` routes — these
 * are the lenses that have their own page under `app/(dashboard)/design-system/`.
 *
 * `shotgun`, `code`, and `storybook` are intentionally absent: they are
 * **per-resource tabs** opened from the Inspector (e.g. "View JSX" on a
 * component, "Open in Storybook", clicking a shotgun variant), not
 * standalone workspaces, and routing to them would 404. They remain
 * valid `OpenTab` kinds in `workbench-tabs.ts` so resource tabs of those
 * kinds keep working — they just don't get their own slot in the strip.
 *
 * See: `frontend/src/lib/design-system/__tests__/workbench-tabs.test.ts`
 *      → "WORKSPACE_ENTRIES" suite, which guards this list.
 */
export const WORKSPACE_ENTRIES: readonly Entry[] = [
  { id: "catalog", href: "/design-system/catalog", label: "Catalog", icon: LayoutGrid },
  {
    id: "inspector",
    href: "/design-system/inspector",
    label: "Inspector",
    icon: MousePointerClick,
  },
  { id: "tokens", href: "/design-system/tokens", label: "Tokens", icon: Palette },
  { id: "screens", href: "/design-system/screens", label: "Screens", icon: Monitor },
  {
    id: "sequences",
    href: "/design-system/sequences",
    label: "Sequences",
    icon: GitBranch,
  },
  { id: "graph", href: "/design-system/graph", label: "Graph", icon: Workflow },
  { id: "docs", href: "/design-system/docs", label: "Docs", icon: BookOpen },
  { id: "table", href: "/design-system/table", label: "Table", icon: Table2 },
] as const;

export function WorkspaceTabs({
  activeWorkspace,
  className,
  variant = "default",
}: WorkspaceTabsProps) {
  return (
    <div
      data-testid="workbench-workspace-tabs"
      role="tablist"
      aria-label="Design-system workspaces"
      className={cn(
        "relative flex shrink-0 items-center gap-0.5 overflow-x-auto border-b bg-background/95 px-2",
        "[scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
        variant === "compact" ? "h-9" : "h-10",
        className,
      )}
    >
      {WORKSPACE_ENTRIES.map((entry) => {
        const active = entry.id === activeWorkspace;
        const Icon = entry.icon;
        return (
          <Link
            key={entry.id}
            href={entry.href}
            role="tab"
            aria-selected={active}
            aria-current={active ? "page" : undefined}
            data-testid={`workspace-tab-${entry.id}`}
            data-state={active ? "active" : "inactive"}
            className={cn(
              "group relative inline-flex h-full shrink-0 items-center gap-1.5 px-3 text-sm font-medium transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              active
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="size-3.5" aria-hidden />
            <span className={cn(variant === "compact" && "sr-only md:not-sr-only")}>
              {entry.label}
            </span>
            {/* Active underline. Drawn as a pseudo via Tailwind so it
                rides the bottom border of the strip. */}
            <span
              aria-hidden
              className={cn(
                "absolute inset-x-2 bottom-0 h-0.5 rounded-t-full transition-opacity",
                active ? "bg-foreground opacity-100" : "opacity-0",
              )}
            />
          </Link>
        );
      })}
    </div>
  );
}
