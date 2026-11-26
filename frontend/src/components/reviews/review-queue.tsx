"use client";

/**
 * Slim queue beside the PR: the inbox's PRs grouped by verdict (Needs fixes,
 * Ready, Reviewing, Not reviewed), with a quick text search.
 */
import { useMemo, useState, type RefObject } from "react";
import Link from "next/link";
import { ChevronDown, Search } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { ReviewInboxItem } from "@/lib/api/reviews";
import { matchesText } from "@/lib/reviews/filters";
import { deriveVerdict, verdictInputFromInbox, type VerdictKind } from "@/lib/reviews/verdict";

import { VerdictIcon } from "./review-glyphs";
import { prHref } from "./use-review-data";

const GROUPS: { kind: VerdictKind; label: string }[] = [
  { kind: "blocked", label: "Needs fixes" },
  { kind: "ready", label: "Ready" },
  { kind: "reviewing", label: "Reviewing" },
  { kind: "stale", label: "Stale" },
  { kind: "unreviewed", label: "Not reviewed" },
];

export interface QueueEntry {
  item: ReviewInboxItem;
  kind: VerdictKind;
}

/** Queue order (group order, then inbox order); J/K walk this list. */
export function queueEntries(items: ReviewInboxItem[], text: string): QueueEntry[] {
  const entries = items
    .filter((i) => matchesText(i, text))
    .map((item) => ({ item, kind: deriveVerdict(verdictInputFromInbox(item)).kind }));
  return GROUPS.flatMap((g) => entries.filter((e) => e.kind === g.kind));
}

export function ReviewQueue({
  entries,
  loading,
  activeKey,
  carry,
  search,
  onSearch,
  searchRef,
}: {
  entries: QueueEntry[];
  loading: boolean;
  activeKey: string;
  carry: string;
  search: string;
  onSearch: (v: string) => void;
  searchRef: RefObject<HTMLInputElement | null>;
}) {
  const [collapsed, setCollapsed] = useState<ReadonlySet<VerdictKind>>(new Set());
  const grouped = useMemo(
    () => GROUPS.map((g) => ({ ...g, entries: entries.filter((e) => e.kind === g.kind) })),
    [entries]
  );
  return (
    <nav aria-label="Review queue" className="flex h-full min-h-0 flex-col" data-testid="review-queue">
      <div className="border-b p-2">
        <label className="flex items-center gap-2 rounded-md border bg-bg-field-area px-2 focus-within:ring-1 focus-within:ring-ring">
          <Search className="size-3.5 text-muted-foreground" aria-hidden />
          <input
            ref={searchRef}
            value={search}
            onChange={(e) => onSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") e.currentTarget.blur();
            }}
            placeholder="Press / to search"
            aria-label="Search the queue"
            className="h-8 min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          />
        </label>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-none">
        {loading && entries.length === 0 ? (
          <div className="space-y-3 p-3">
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i}>
                <Skeleton className="h-4 w-5/6" />
                <Skeleton className="mt-1.5 h-3 w-1/2" />
              </div>
            ))}
          </div>
        ) : entries.length === 0 ? (
          <p className="p-4 text-sm text-muted-foreground">No pull requests in this view.</p>
        ) : (
          grouped
            .filter((g) => g.entries.length > 0)
            .map((g) => {
              const isCollapsed = collapsed.has(g.kind);
              return (
                <section key={g.kind}>
                  <button
                    type="button"
                    onClick={() =>
                      setCollapsed((prev) => {
                        const next = new Set(prev);
                        if (next.has(g.kind)) next.delete(g.kind);
                        else next.add(g.kind);
                        return next;
                      })
                    }
                    aria-expanded={!isCollapsed}
                    className="sticky top-0 z-[1] flex w-full items-center gap-1.5 border-b bg-background px-3 py-1.5 text-left font-mono text-2xs tracking-wide text-muted-foreground uppercase hover:bg-bg-hover"
                  >
                    <ChevronDown
                      className={cn("size-3 transition-transform", isCollapsed && "-rotate-90")}
                      aria-hidden
                    />
                    {g.label}
                    <span className="ml-auto tabular-nums">{g.entries.length}</span>
                  </button>
                  {isCollapsed ? null : (
                    <ul>
                      {g.entries.map(({ item, kind }) => {
                        const key = `${item.repo}#${item.pr_number}`;
                        const active = key === activeKey;
                        return (
                          <li key={key}>
                            <Link
                              href={prHref(item, carry)}
                              aria-current={active ? "page" : undefined}
                              data-testid={`review-queue-item-${item.pr_number}`}
                              className={cn(
                                "flex gap-2 border-b px-3 py-2.5 text-sm hover:bg-bg-hover focus-visible:bg-bg-hover focus-visible:outline-none",
                                active && "bg-bg-selected/60"
                              )}
                            >
                              <VerdictIcon kind={kind} className="mt-0.5 size-3.5" />
                              <span className="min-w-0">
                                <span className="line-clamp-2">
                                  <span className="text-muted-foreground">#{item.pr_number}</span>{" "}
                                  {item.title || item.repo}
                                </span>
                                <span className="mt-0.5 block truncate font-mono text-2xs text-muted-foreground">
                                  {[
                                    item.author,
                                    item.score != null ? `${item.score}/5` : null,
                                    item.open_total > 0
                                      ? `${item.open_total} ${item.open_total === 1 ? "issue" : "issues"}`
                                      : null,
                                  ]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </span>
                              </span>
                            </Link>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </section>
              );
            })
        )}
      </div>
    </nav>
  );
}
