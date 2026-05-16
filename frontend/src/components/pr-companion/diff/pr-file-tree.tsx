"use client";

import { useMemo } from "react";
import {
  ChevronDown,
  ChevronRight,
  FileCode,
  FileMinus,
  FilePen,
  FilePlus,
  Files,
  Replace,
} from "lucide-react";

import { Button } from "@/components/ui/button";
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
}

type TreeNode =
  | { kind: "dir"; name: string; path: string; children: TreeNode[] }
  | { kind: "file"; name: string; path: string; file: PRFile; id: string };

function buildTree(files: PRFile[]): TreeNode {
  const root: TreeNode = { kind: "dir", name: "", path: "", children: [] };
  files.forEach((file, index) => {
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
}

function FileRow({ node, depth, isActive, onSelect, originatingPR }: FileRowProps) {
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
        <span className="min-w-0 flex-1 truncate" title={node.path}>
          {node.name}
        </span>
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
}

function DirRow({ node, depth, activeFileId, onSelect, originatingPRByFile }: DirRowProps) {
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
            />
          ) : (
            <FileRow
              key={child.id}
              node={child}
              depth={depth + 1}
              isActive={child.id === activeFileId}
              onSelect={onSelect}
              originatingPR={originatingPRByFile?.get(child.file.filename)}
            />
          )
        )}
      </ul>
    </li>
  );
}

export function PrFileTree({ files, activeFileId, onSelect, originatingPRByFile }: PrFileTreeProps) {
  const tree = useMemo(() => buildTree(files), [files]);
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
      <div className="min-h-0 flex-1 overflow-y-auto py-1">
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
                />
              ) : (
                <FileRow
                  key={child.id}
                  node={child}
                  depth={0}
                  isActive={child.id === activeFileId}
                  onSelect={onSelect}
                  originatingPR={originatingPRByFile?.get(child.file.filename)}
                />
              )
            )}
        </ul>
      </div>
    </nav>
  );
}

// Re-exported helper so the consumer can show "open in GitHub" affordances.
export function PrFileTreeOpenInGithubLink({
  url,
  label,
}: {
  url: string;
  label?: string;
}) {
  return (
    <Button asChild variant="ghost" size="xs">
      <a href={url} target="_blank" rel="noreferrer">
        {label || "Open in GitHub"}
        <ChevronRight className="size-3" aria-hidden />
      </a>
    </Button>
  );
}
