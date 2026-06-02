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
import type { ComponentType } from "react";

import type { WorkspaceId } from "@/lib/design-system/workbench-tabs";

interface WorkspaceEntry {
  id: WorkspaceId;
  href: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

/**
 * The strip lists only real `/design-system/<workspace>` routes.
 * `shotgun`, `code`, and `storybook` are per-resource tabs opened from
 * the Inspector, not standalone workspaces.
 */
export const WORKSPACE_ENTRIES: readonly WorkspaceEntry[] = [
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
