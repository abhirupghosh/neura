"use client";

import { useEffect, useMemo, useState } from "react";
import { Search, X } from "lucide-react";

import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { useTokensByFamily } from "@/lib/design-system/hooks";
import type { BlockStatus, Token } from "@/lib/design-system/types";

import type { FamilyMeta } from "./family-constants";
import { TokenCard } from "./token-card";
import { TokenDrawer } from "./token-drawer";
import { TokenEmptyCard } from "./token-empty-card";
import { TokenFamilyHeader } from "./token-family-header";

interface TokenFamilyPaneProps {
  meta: FamilyMeta;
  /**
   * When the lens-level status filter is set, pass it in so the pane can
   * apply it on top of its in-family search. `null`/`"all"` disables the
   * filter.
   */
  statusFilter: BlockStatus | "all";
  /** Notifies parent of latest count so the rail badges stay fresh. */
  onCount?: (family: string, count: number) => void;
}

const PLACEHOLDER_SLOTS = 6;

/**
 * Right-hand pane: family header + filter row + token grid (or empty
 * scaffolding when no rows exist). All token data flows through SWR
 * (`useTokensByFamily`), which dedupes against the rail's pre-fetch.
 */
export function TokenFamilyPane({
  meta,
  statusFilter,
  onCount,
}: TokenFamilyPaneProps) {
  const { data, isLoading, error } = useTokensByFamily(meta.family);
  const tokens = useMemo<Token[]>(() => data ?? [], [data]);

  const [search, setSearch] = useState("");
  const [drawerToken, setDrawerToken] = useState<Token | null>(null);

  // Update the parent rail's count badge whenever data arrives.
  useEffect(() => {
    if (typeof onCount === "function" && data) {
      onCount(meta.family, data.length);
    }
  }, [data, meta.family, onCount]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return tokens.filter((t) => {
      if (statusFilter !== "all" && t.status !== statusFilter) return false;
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) ||
        (t.description ?? "").toLowerCase().includes(q)
      );
    });
  }, [tokens, statusFilter, search]);

  const lastUpdatedAt = useMemo(() => {
    if (tokens.length === 0) return null;
    return tokens.reduce<string | null>((acc, t) => {
      const candidate = t.updated_at ?? t.created_at ?? null;
      if (!candidate) return acc;
      if (!acc) return candidate;
      return new Date(candidate) > new Date(acc) ? candidate : acc;
    }, null);
  }, [tokens]);

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-6 px-4 py-4 md:px-8 md:py-6">
      <TokenFamilyHeader
        meta={meta}
        count={tokens.length}
        lastUpdatedAt={lastUpdatedAt}
        loading={isLoading}
      />

      <div className="flex flex-wrap items-center gap-3" role="search">
        <div className="relative max-w-xs flex-1">
          <Search
            className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={`Filter ${meta.label.toLowerCase()} tokens…`}
            aria-label={`Filter tokens in family ${meta.label}`}
            className="h-8 pr-7 pl-7 text-xs"
          />
          {search ? (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear filter"
              className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            >
              <X className="h-3 w-3" aria-hidden />
            </button>
          ) : null}
        </div>
        <div className="text-[11px] text-muted-foreground">
          showing{" "}
          <span className="font-mono tabular-nums">{filtered.length}</span> of{" "}
          <span className="font-mono tabular-nums">{tokens.length}</span>
          {statusFilter !== "all" ? (
            <>
              {" "}
              · status =&nbsp;
              <code className="rounded bg-muted px-1 font-mono">
                {statusFilter}
              </code>
            </>
          ) : null}
        </div>
      </div>

      {error ? (
        <div
          role="alert"
          className="rounded-md border border-rose-500/40 bg-rose-500/5 px-3 py-2 text-xs text-rose-700"
        >
          Could not load tokens for <code>{meta.family}</code>. The
          backend may be offline or unauthenticated.
        </div>
      ) : null}

      <TokenGrid
        meta={meta}
        tokens={filtered}
        loading={isLoading}
        onSelect={setDrawerToken}
      />

      <TokenDrawer
        open={!!drawerToken}
        onOpenChange={(open) => {
          if (!open) setDrawerToken(null);
        }}
        token={drawerToken}
        meta={drawerToken ? meta : null}
      />
    </div>
  );
}

interface TokenGridProps {
  meta: FamilyMeta;
  tokens: Token[];
  loading: boolean;
  onSelect: (token: Token) => void;
}

function TokenGrid({ meta, tokens, loading, onSelect }: TokenGridProps) {
  // No data → empty-state scaffolding (the dominant state today).
  if (!loading && tokens.length === 0) {
    return (
      <section
        aria-label={`Empty state for family ${meta.label}`}
        data-testid={`family-pane-${meta.family}-empty`}
        className="flex flex-col gap-4"
      >
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: PLACEHOLDER_SLOTS }).map((_, i) => (
            <TokenEmptyCard key={i} meta={meta} />
          ))}
        </div>
        <p className="max-w-2xl text-[11px] leading-relaxed text-muted-foreground">
          This pane will fill in as soon as rows of family{" "}
          <code className="font-mono">{meta.family}</code> land in{" "}
          <code className="font-mono">design_tokens</code>. The grid above
          previews what each card will look like once the JSON value lands
          per row.
        </p>
      </section>
    );
  }

  return (
    <section
      data-testid={`family-pane-${meta.family}-grid`}
      className={cn(
        "grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3",
        loading && "opacity-60",
      )}
    >
      {tokens.map((token) => (
        <TokenCard
          key={token.id}
          token={token}
          meta={meta}
          onSelect={onSelect}
        />
      ))}
    </section>
  );
}
