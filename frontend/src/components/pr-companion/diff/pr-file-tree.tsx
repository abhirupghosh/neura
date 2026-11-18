"use client";

import { useMemo, type ReactNode } from "react";
import {
  CheckCircle2,
  ChevronDown,
  FileCode,
  FileMinus,
  FilePen,
  FilePlus,
  Files,
  Replace,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { PRFile, PRFileStatus } from "@/lib/api/pr-diff";
import { PROriginatingPill } from "../stack/pr-originating-pill";

interface PrFileTreeProps {
  files: PRFile[];
  /** Hash anchor of the active file, e.g. `file-2`. */
  activeFileId?: string;
  /** Invoked when a file row is clicked. The view scrolls the file into view. */
  onSelect: (fileId: string) => void;
  /**
   * Optional filename → originating-PR-number map (Phase 9). When the
   * current PR is part of a stack, files first introduced upstack get
   * a "from #N" pill next to the row label.
   */
  originatingPRByFile?: Map<string, number>;
  /**
   * Review mode: hides files the predicate rejects (ids stay those of the
   * full list, so `file-N` anchors keep working).
   */
  visible?: (file: PRFile) => boolean;
  /** Review mode: filename -> finding count and most severe level. */
  findingBadges?: Map<string, FileFindingBadge>;
  /** Review mode: filenames marked Reviewed in this browser. */
  reviewed?: ReadonlySet<string>;
  /** Rendered under the header, e.g. a filter input. */
  toolbar?: ReactNode;
}

export interface FileFindingBadge {
  count: number;
  severity: string;
}

type TreeNode =
  | { kind: "dir"; name: string; path: string; children: TreeNode[] }
  | { kind: "file"; name: string; path: string; file: PRFile; id: string };

function buildTree(files: PRFile[], visible?: (file: PRFile) => boolean): TreeNode {
  const root: TreeNode = { kind: "dir", name: "", path: "", children: [] };
  files.forEach((file, index) => {
    if (visible && !visible(file)) return;
    const segments = file.filename.split("/");
    let cursor = root;
    let parentPath = "";
    segments.forEach((segment, i) => {
      const isLeaf = i === segments.length - 1;
      const nextPath = parentPath ? `${parentPath}/${segment}` : segment;
      if (isLeaf) {
        (cursor as Extract<TreeNode, { kind: "dir" }>).children.push({
          kind: "file",
          name: segment,
          path: nextPath,
          file,
          id: `file-${index}`,
        });
        return;
      }
      const dirs = (cursor as Extract<TreeNode, { kind: "dir" }>).children;
      let dir = dirs.find(
        (child): child is Extract<TreeNode, { kind: "dir" }> =>
          child.kind === "dir" && child.name === segment
      );
      if (!dir) {
        dir = { kind: "dir", name: segment, path: nextPath, children: [] };
        dirs.push(dir);
      }
      cursor = dir;
      parentPath = nextPath;
    });
  });
  // Collapse single-child directory chains (foo -> bar -> file.ts becomes foo/bar)
  const collapse = (node: TreeNode): TreeNode => {
    if (node.kind === "file") return node;
    let current = node;
    while (
      current.children.length === 1 &&
      current.children[0].kind === "dir" &&
      current.name // never collapse the root
    ) {
      const only = current.children[0];
      current = {
        kind: "dir",
        name: `${current.name}/${only.name}`,
        path: only.path,
        children: only.children,
      };
    }
    return { ...current, children: current.children.map(collapse) };
  };
  return collapse(root);
}

function statusBadge(status: PRFileStatus) {
  switch (status) {
    case "added":
      return { Icon: FilePlus, label: "A", className: "text-surface-success-foreground" };
    case "removed":
      return { Icon: FileMinus, label: "D", className: "text-surface-error-foreground" };
    case "renamed":
      return { Icon: Replace, label: "R", className: "text-surface-info-foreground" };
    case "copied":
      return { Icon: Files, label: "C", className: "text-surface-info-foreground" };
    default:
      return { Icon: FilePen, label: "M", className: "text-muted-foreground" };
  }
}

interface FileRowProps {
  node: Extract<TreeNode, { kind: "file" }>;
  depth: number;
  isActive: boolean;
  onSelect: (fileId: string) => void;
  originatingPR?: number;
  findingBadge?: FileFindingBadge;
  reviewed?: boolean;
}

function FileRow({
  node,
  depth,
  isActive,
  onSelect,
  originatingPR,
  findingBadge,
  reviewed,
}: FileRowProps) {
  const badge = statusBadge(node.file.status);
  return (
    <li>
      <button
        type="button"
        data-testid={`pr-file-tree-row-${node.id}`}
        onClick={() => onSelect(node.id)}
        className={cn(
          "flex w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-left text-xs hover:bg-muted",
          isActive && "bg-muted font-medium"
        )}
        style={{ paddingLeft: `${depth * 12 + 8}px` }}
        aria-current={isActive ? "true" : undefined}
      >
        <span
          aria-hidden
          className={cn(
            "inline-flex size-4 shrink-0 items-center justify-center rounded text-[10px] font-bold",
            badge.className
          )}
          title={node.file.status}
        >
          {badge.label}
        </span>
        <span
          className={cn("min-w-0 flex-1 truncate", reviewed && "text-muted-foreground")}
          title={node.path}
        >
          {node.name}
        </span>
        {reviewed ? (
          <CheckCircle2
            className="size-3 shrink-0 text-muted-foreground"
            aria-label="Reviewed"
            data-testid={`pr-file-tree-reviewed-${node.id}`}
          />
        ) : null}
        {findingBadge ? (
          <span
            data-testid={`pr-file-tree-findings-${node.id}`}
            className={cn(
              "inline-flex shrink-0 items-center gap-0.5 rounded border px-1 font-mono text-[10px] leading-4",
              findingBadge.severity === "P0" || findingBadge.severity === "P1"
                ? "border-surface-error-border bg-surface-error text-surface-error-foreground"
                : findingBadge.severity === "P2"
                  ? "border-surface-warning-border bg-surface-warning text-surface-warning-foreground"
                  : "border-border bg-muted text-muted-foreground"
            )}
            aria-label={`${findingBadge.count} review finding${findingBadge.count === 1 ? "" : "s"}, most severe ${findingBadge.severity}`}
          >
            {findingBadge.severity}
            {findingBadge.count > 1 ? <span>×{findingBadge.count}</span> : null}
          </span>
        ) : null}
        {originatingPR ? (
          <PROriginatingPill prNumber={originatingPR} className="shrink-0" />
        ) : null}
        <span
          className="shrink-0 text-[10px] tabular-nums text-muted-foreground"
          aria-label={`${node.file.additions} additions, ${node.file.deletions} deletions`}
        >
          <span className="text-surface-success-foreground">+{node.file.additions}</span>{" "}
          <span className="text-surface-error-foreground">-{node.file.deletions}</span>
        </span>
      </button>
    </li>
  );
}

interface DirRowProps {
  node: Extract<TreeNode, { kind: "dir" }>;
  depth: number;
  activeFileId?: string;
  onSelect: (fileId: string) => void;
  originatingPRByFile?: Map<string, number>;
  findingBadges?: Map<string, FileFindingBadge>;
  reviewed?: ReadonlySet<string>;
}

function DirRow({
  node,
  depth,
  activeFileId,
  onSelect,
  originatingPRByFile,
  findingBadges,
  reviewed,
}: DirRowProps) {
  // All directories default to expanded — most PRs touch a small set of dirs.
  return (
    <li>
      <div
        className="flex items-center gap-1 px-2 py-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase"
        style={{ paddingLeft: `${depth * 12 + 4}px` }}
      >
        <ChevronDown className="size-3" aria-hidden />
        <span className="truncate" title={node.path}>
          {node.name}
        </span>
      </div>
      <ul className="space-y-0.5">
        {node.children.map((child) =>
          child.kind === "dir" ? (
            <DirRow
              key={child.path}
              node={child}
              depth={depth + 1}
              activeFileId={activeFileId}
              onSelect={onSelect}
              originatingPRByFile={originatingPRByFile}
              findingBadges={findingBadges}
              reviewed={reviewed}
            />
          ) : (
            <FileRow
              key={child.id}
              node={child}
              depth={depth + 1}
              isActive={child.id === activeFileId}
              onSelect={onSelect}
              originatingPR={originatingPRByFile?.get(child.file.filename)}
              findingBadge={findingBadges?.get(child.file.filename)}
              reviewed={reviewed?.has(child.file.filename)}
            />
          )
        )}
      </ul>
    </li>
  );
}

export function PrFileTree({
  files,
  activeFileId,
  onSelect,
  originatingPRByFile,
  visible,
  findingBadges,
  reviewed,
  toolbar,
}: PrFileTreeProps) {
  const tree = useMemo(() => buildTree(files, visible), [files, visible]);
  const totals = useMemo(
    () =>
      files.reduce(
        (acc, file) => {
          acc.additions += file.additions;
          acc.deletions += file.deletions;
          return acc;
        },
        { additions: 0, deletions: 0 }
      ),
    [files]
  );

  if (files.length === 0) {
    return (
      <div className="rounded-md border border-dashed px-3 py-6 text-center text-sm text-muted-foreground">
        No changed files
      </div>
    );
  }

  return (
    <nav
      aria-label="Changed files"
      data-testid="pr-file-tree"
      className="flex h-full min-w-0 flex-col rounded-md border bg-background"
    >
      <header className="flex items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex min-w-0 items-center gap-1.5 text-sm font-medium">
          <FileCode className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          <span>Files</span>
          <span className="text-xs font-normal text-muted-foreground">({files.length})</span>
        </div>
        <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">
          <span className="text-surface-success-foreground">+{totals.additions}</span>{" "}
          <span className="text-surface-error-foreground">-{totals.deletions}</span>
        </span>
      </header>
      {toolbar}
      <div className="min-h-0 flex-1 overflow-y-auto py-1">
        {tree.kind === "dir" && tree.children.length === 0 ? (
          <p className="px-3 py-4 text-center text-xs text-muted-foreground">
            No files match the filter.
          </p>
        ) : null}
        <ul className="space-y-0.5">
          {tree.kind === "dir" &&
            tree.children.map((child) =>
              child.kind === "dir" ? (
                <DirRow
                  key={child.path}
                  node={child}
                  depth={0}
                  activeFileId={activeFileId}
                  onSelect={onSelect}
                  originatingPRByFile={originatingPRByFile}
                  findingBadges={findingBadges}
                  reviewed={reviewed}
                />
              ) : (
                <FileRow
                  key={child.id}
                  node={child}
                  depth={0}
                  isActive={child.id === activeFileId}
                  onSelect={onSelect}
                  originatingPR={originatingPRByFile?.get(child.file.filename)}
                  findingBadge={findingBadges?.get(child.file.filename)}
                  reviewed={reviewed?.has(child.file.filename)}
                />
              )
            )}
        </ul>
      </div>
    </nav>
  );
}
