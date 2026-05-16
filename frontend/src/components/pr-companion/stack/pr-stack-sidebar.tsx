"use client";

/**
 * Right-rail sidebar listing every PR in the current PR's stack
 * (Phase 9 of NEURA-500). Renders only when entries.length > 1 — lone PRs
 * are the dominant case in this repo and a single-entry list would be
 * visual noise.
 *
 * Visual model: a vertical chain from root (position 0, bottom) to tip
 * (top), connected by a left-edge guide line. The current PR is
 * accented and bears a "current" indicator. Truncation stubs surface
 * when the backend caps parents or children.
 */

import { useRouter } from "next/navigation";
import { CheckCircle2, ChevronDown, GitMerge, Layers, XCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { useMediaQuery } from "@/components/pr-companion/diff/use-media-query";
import { cn } from "@/lib/utils";
import { pathForStackEntry, type PRStackEntry } from "@/lib/pr-stack";
import { usePRStack } from "./pr-stack-context";

export function PRStackSidebar() {
  const { owner, repo, stack, isLoading, hasStack } = usePRStack();
  const router = useRouter();
  // Phase 3 (NEURA-505): on `<lg` viewports the right rail collapses into the
  // main column and a long stack list pushes the diff offscreen. Render as
  // a collapsible accordion (closed by default) so the section header stays
  // visible but the list stays opt-in. Desktop keeps the always-open layout.
  const isCompactLayout = useMediaQuery("(max-width: 1023px)");

  // Don't render the heading + frame while we're loading the first
  // response — we don't yet know if this PR is part of a stack.
  if (isLoading) return null;
  if (!stack || !hasStack) return null;

  // Display tip → root so the "newest" PR (the tip) is at the top of
  // the column; matches Graphite and how engineers describe stacks
  // ("PR on top of PR on top of PR").
  const ordered = [...stack.entries].sort((a, b) => b.position - a.position);

  const headerInner = (
    <div className="flex items-center justify-between gap-2 border-b pb-2">
      <div className="flex min-w-0 items-center gap-2">
        <Layers className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <h3
          id="pr-stack-sidebar-heading"
          className="truncate text-sm font-semibold"
        >
          PR stack
        </h3>
      </div>
      <span className="shrink-0 text-xs text-muted-foreground">
        {stack.entries.length}
      </span>
    </div>
  );

  const stackList = (
    <ol className="relative mt-3 space-y-2 pl-4">
      {/* connecting guide line */}
      <span
        aria-hidden
        className="absolute top-2 bottom-2 left-[7px] w-px bg-border"
      />

      {stack.truncated_children ? (
        <TruncationStub label="… more children above" />
      ) : null}

      {ordered.map((entry, idx) => {
        const isTip = idx === 0 && !stack.truncated_children;
        const isRoot =
          idx === ordered.length - 1 && !stack.truncated_parents;
        return (
          <li key={entry.number}>
            <StackEntryRow
              entry={entry}
              onClick={() =>
                router.push(pathForStackEntry(owner, repo, entry))
              }
              positionTag={isTip ? "Tip" : isRoot ? "Root" : null}
            />
          </li>
        );
      })}

      {stack.truncated_parents ? (
        <TruncationStub label="… more parents below" />
      ) : null}
    </ol>
  );

  if (isCompactLayout) {
    return (
      <details
        data-testid="pr-stack-sidebar"
        data-collapsible="true"
        className="group min-w-0 rounded-md border bg-card p-3 text-card-foreground [&>summary]:list-none [&>summary::-webkit-details-marker]:hidden"
        aria-labelledby="pr-stack-sidebar-heading"
      >
        <summary
          data-testid="pr-stack-sidebar-toggle"
          className="flex cursor-pointer items-center justify-between gap-2 border-b pb-2"
        >
          <div className="flex min-w-0 items-center gap-2">
            <Layers className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <h3
              id="pr-stack-sidebar-heading"
              className="truncate text-sm font-semibold"
            >
              PR stack
            </h3>
            <span className="shrink-0 text-xs text-muted-foreground">
              ({stack.entries.length})
            </span>
          </div>
          <ChevronDown
            className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180"
            aria-hidden
          />
        </summary>
        {stackList}
      </details>
    );
  }

  return (
    <section
      aria-labelledby="pr-stack-sidebar-heading"
      data-testid="pr-stack-sidebar"
      className="min-w-0 rounded-md border bg-card p-3 text-card-foreground"
    >
      {headerInner}
      {stackList}
    </section>
  );
}

interface StackEntryRowProps {
  entry: PRStackEntry;
  onClick: () => void;
  positionTag: "Tip" | "Root" | null;
}

function StackEntryRow({ entry, onClick, positionTag }: StackEntryRowProps) {
  return (
    <div className="relative">
      {/* node dot on the guide line */}
      <span
        aria-hidden
        className={cn(
          "absolute -left-[13px] top-2.5 size-2 rounded-full border",
          entry.is_current
            ? "border-primary bg-primary"
            : "border-border bg-background"
        )}
      />
      <button
        type="button"
        onClick={onClick}
        aria-current={entry.is_current ? "page" : undefined}
        data-testid={`pr-stack-entry-${entry.number}`}
        className={cn(
          "w-full min-w-0 rounded-md border bg-background px-2.5 py-2 text-left transition hover:bg-muted",
          entry.is_current && "border-primary/40 bg-primary/5"
        )}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="flex items-center gap-1.5 text-xs">
              <span className="font-mono text-muted-foreground">
                #{entry.number}
              </span>
              {entry.is_current ? (
                <span
                  className="text-[10px] font-semibold tracking-wide text-primary uppercase"
                  data-testid="pr-stack-current-marker"
                >
                  ● current
                </span>
              ) : null}
              {positionTag ? (
                <span className="text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
                  · {positionTag}
                </span>
              ) : null}
            </p>
            <p className="mt-1 truncate text-sm font-medium" title={entry.title}>
              {entry.title}
            </p>
            <p
              className="mt-1 truncate font-mono text-[10px] text-muted-foreground"
              title={`${entry.head_ref} → ${entry.base_ref}`}
            >
              {entry.head_ref} → {entry.base_ref}
            </p>
            <p className="mt-1 text-[10px] text-muted-foreground">
              @{entry.author.login}
            </p>
          </div>
          <StatePill state={entry.state} />
        </div>
      </button>
    </div>
  );
}

function StatePill({ state }: { state: PRStackEntry["state"] }) {
  if (state === "merged") {
    return (
      <Badge
        variant="outline"
        className="shrink-0 border-surface-info-border text-[10px] text-surface-info-foreground"
      >
        <GitMerge className="mr-0.5 size-3" aria-hidden />
        merged
      </Badge>
    );
  }
  if (state === "closed") {
    return (
      <Badge
        variant="outline"
        className="shrink-0 border-surface-error-border text-[10px] text-surface-error-foreground"
      >
        <XCircle className="mr-0.5 size-3" aria-hidden />
        closed
      </Badge>
    );
  }
  return (
    <Badge
      variant="outline"
      className="shrink-0 border-surface-success-border text-[10px] text-surface-success-foreground"
    >
      <CheckCircle2 className="mr-0.5 size-3" aria-hidden />
      open
    </Badge>
  );
}

function TruncationStub({ label }: { label: string }) {
  return (
    <li className="relative">
      <span
        aria-hidden
        className="absolute -left-[12px] top-2.5 size-1.5 rounded-full bg-border"
      />
      <p className="text-[11px] text-muted-foreground italic">{label}</p>
    </li>
  );
}
