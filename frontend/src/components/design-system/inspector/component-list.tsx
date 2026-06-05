/**
 * Searchable, keyboard-navigable list of every component, grouped by
 * category. The same list is reused on the index page and as the
 * left rail of the detail page. A `compact` prop tightens the layout
 * for the rail.
 */
"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { useComponents } from "@/lib/design-system/hooks";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";

interface ComponentListProps {
  /** Currently selected slug (highlighted in the list). */
  activeSlug?: string;
  /** Initial search value (e.g. from `?q=`). */
  initialSearch?: string;
  /** Tighten layout for the detail-page rail. */
  compact?: boolean;
  /** Mirror the search input value back to the URL as `?q=`. */
  syncSearchToUrl?: boolean;
}

const STATUS_DOT: Record<BlockStatus, string> = {
  approved: "bg-surface-success-foreground",
  proposed: "bg-surface-warning-foreground",
  draft: "bg-muted-foreground/60",
  rejected: "bg-surface-error-foreground",
  deprecated: "bg-muted-foreground",
};

function groupByCategory(rows: DSComponent[]): Array<[string, DSComponent[]]> {
  const groups = new Map<string, DSComponent[]>();
  for (const row of rows) {
    const key = row.category || "uncategorised";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }
  return Array.from(groups.entries())
    .map(
      ([cat, items]) =>
        [cat, items.sort((a, b) => a.slug.localeCompare(b.slug))] as [
          string,
          DSComponent[],
        ],
    )
    .sort((a, b) => a[0].localeCompare(b[0]));
}

export function ComponentList({
  activeSlug,
  initialSearch = "",
  compact = false,
  syncSearchToUrl = false,
}: ComponentListProps) {
  const { data, isLoading, error } = useComponents();
  const [search, setSearch] = useState(initialSearch);
  const router = useRouter();
  const listRef = useRef<HTMLDivElement | null>(null);

  // Keep a stable ref to the latest search value so the debounced timer
  // callback can read it without being listed as an effect dependency
  // (avoids the no-effect-event-handler diagnostic for the setTimeout callback).
  const searchRef = useRef(search);
  useEffect(() => {
    searchRef.current = search;
  });

  // Mirror search → URL (without scroll) only when explicitly requested.
  useEffect(() => {
    if (!syncSearchToUrl) return;
    const t = setTimeout(() => {
      const url = new URL(window.location.href);
      const q = searchRef.current;
      if (q) url.searchParams.set("q", q);
      else url.searchParams.delete("q");
      window.history.replaceState({}, "", url.toString());
    }, 200);
    return () => clearTimeout(t);
  }, [search, syncSearchToUrl]);

  const filtered = useMemo(() => {
    if (!data) return [];
    const q = search.trim().toLowerCase();
    if (!q) return data;
    return data.filter(
      (c) =>
        c.slug.toLowerCase().includes(q) ||
        c.name.toLowerCase().includes(q) ||
        (c.category ?? "").toLowerCase().includes(q),
    );
  }, [data, search]);

  const flatSlugs = useMemo(
    () => filtered.map((c) => c.slug),
    [filtered],
  );

  // Keep a ref to the latest reactive values so the event listener never
  // needs to be re-registered (avoids the no-effect-event-handler diagnostic).
  const keyNavStateRef = useRef({ flatSlugs, activeSlug, router });
  useEffect(() => {
    keyNavStateRef.current = { flatSlugs, activeSlug, router };
  });

  // j/k keyboard navigation when the list (or any descendant) has focus.
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (!listRef.current) return;
      if (!listRef.current.contains(document.activeElement)) return;
      if (e.key !== "j" && e.key !== "k" && e.key !== "Enter") return;
      const tag = (document.activeElement?.tagName ?? "").toLowerCase();
      if (tag === "input" || tag === "textarea") return; // don't hijack search

      const { flatSlugs: slugs, activeSlug: active, router: nav } = keyNavStateRef.current;
      const current = active ?? "";
      const idx = slugs.indexOf(current);
      let nextIdx = idx;
      if (e.key === "j") nextIdx = Math.min(slugs.length - 1, idx + 1);
      if (e.key === "k") nextIdx = Math.max(0, idx - 1);
      if (e.key === "Enter" && idx >= 0) {
        nav.push(`/design-system/inspector/${slugs[idx]}`);
        e.preventDefault();
        return;
      }
      if (nextIdx !== idx && slugs[nextIdx]) {
        nav.push(`/design-system/inspector/${slugs[nextIdx]}`);
        e.preventDefault();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  const grouped = useMemo(() => groupByCategory(filtered), [filtered]);

  return (
    <div
      className={cn(
        "flex h-full min-h-0 flex-col",
        compact ? "" : "rounded-lg border bg-card",
      )}
      ref={listRef}
    >
      <div
        className={cn(
          "flex items-center gap-2 border-b px-3 py-2.5",
          compact && "px-2 py-2",
        )}
      >
        <Search className="size-3.5 shrink-0 text-muted-foreground" />
        <Input
          aria-label="Search components"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search components…"
          className="h-7 border-0 bg-transparent px-0 text-sm shadow-none focus-visible:ring-0"
        />
      </div>

      <section
        data-testid="inspector-component-list"
        aria-label="Components"
        className="flex-1 overflow-y-auto py-1"
      >
        {error ? (
          <p className="px-3 py-2 text-xs text-destructive">
            Could not load components.
          </p>
        ) : isLoading ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">Loading…</p>
        ) : filtered.length === 0 ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            No matches for &ldquo;{search}&rdquo;.
          </p>
        ) : (
          grouped.map(([category, items]) => (
            <div key={category} className="mb-2">
              <div
                className={cn(
                  "sticky top-0 z-[1] bg-card/95 px-3 py-1 text-[10px] font-medium uppercase tracking-wider text-muted-foreground backdrop-blur-sm",
                  compact && "px-2 text-[9px]",
                )}
              >
                {category.replace(/_/g, " ")}{" "}
                <span className="font-mono normal-case text-muted-foreground/60">
                  ({items.length})
                </span>
              </div>
              <ul className="flex flex-col">
                {items.map((c) => {
                  const isActive = c.slug === activeSlug;
                  return (
                    <li key={c.id}>
                      <Link
                        href={`/design-system/inspector/${c.slug}`}
                        prefetch={false}
                        data-active={isActive ? "true" : undefined}
                        data-testid={`inspector-list-row-${c.slug}`}
                        /*
                         * NEURA-533 item 10: rows were truncating without an
                         * affordance — designers couldn't see the full slug
                         * or name on hover. We now add a `title` tooltip on
                         * the slug + name (native browser tooltip on hover)
                         * so the full value is recoverable without opening
                         * the inspector.
                         *
                         * The `min-w-0` on the link + the inner spans is
                         * required so the slug doesn't push the name off
                         * the right edge.
                         */
                        title={`${c.slug} — ${c.name}`}
                        className={cn(
                          "group flex min-w-0 items-center gap-2 px-3 py-1.5 text-sm transition-colors",
                          compact && "px-2 py-1 text-[13px]",
                          isActive
                            ? "bg-primary/10 text-foreground"
                            : "text-muted-foreground hover:bg-muted/50 hover:text-foreground",
                        )}
                      >
                        <span
                          aria-hidden
                          className={cn(
                            "size-1.5 shrink-0 rounded-full",
                            STATUS_DOT[c.status],
                          )}
                          title={c.status}
                        />
                        <span className="min-w-0 truncate font-mono text-[11px] text-muted-foreground/80 group-hover:text-foreground/80">
                          {c.slug}
                        </span>
                        <span className="ml-auto min-w-0 truncate text-[12px]">
                          {c.name}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))
        )}
      </section>

      <div
        className={cn(
          "border-t px-3 py-1.5 text-[10px] uppercase tracking-wider text-muted-foreground",
          compact && "px-2 py-1",
        )}
      >
        <span className="font-mono">{filtered.length}</span> /{" "}
        <span className="font-mono">{data?.length ?? 0}</span> components
        <span className="float-right hidden md:inline">
          <kbd className="rounded border bg-muted/40 px-1 text-[10px]">j</kbd>{" "}
          <kbd className="rounded border bg-muted/40 px-1 text-[10px]">k</kbd>{" "}
          to move
        </span>
      </div>
    </div>
  );
}
