import type { WorkspaceId } from "@/lib/design-system/workbench-tabs";

export function resolveWorkspaceFromPath(pathname: string): WorkspaceId | null {
  const match = pathname.match(/^\/design-system\/([^/?#]+)/);
  if (!match) return null;
  const seg = match[1];
  switch (seg) {
    case "catalog":
    case "inspector":
    case "shotgun":
    case "code":
    case "storybook":
    case "tokens":
    case "screens":
    case "sequences":
    case "graph":
    case "docs":
    case "table":
      return seg;
    default:
      return null;
  }
}
