"use client";

/**
 * Top-level Token Library layout (Phase 11 / NEURA-522).
 *
 * Left sidebar = the 10 token families. Right column = the active
 * family's editable token grid + a "Create token" CTA scoped to that
 * family. Selection lives in the URL (`?family=…`) so designers can
 * deep-link.
 *
 * This component is rendered by the route at
 * `app/(dashboard)/design-system/tokens/page.tsx`. Keeping the layout in
 * a component makes the page route file thin and lets us drive it
 * directly in Vitest without spinning up Next routing.
 */

import { Suspense, useCallback, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useTokens } from "@/lib/design-system/tokens";
import type { Token, TokenFamily } from "@/lib/design-system/types";

import { CreateTokenDialog } from "./create-token-dialog";
import { EditableTokenCard } from "./cards";
import {
  DEFAULT_FAMILY,
  FAMILIES,
  FAMILY_BY_KEY,
  getFamilyMeta,
} from "./family-constants";

interface TokensPageProps {
  /** Override the initial family — used in tests + storybook. */
  initialFamily?: TokenFamily;
}

export function TokensPage({ initialFamily }: TokensPageProps = {}) {
  return (
    <Suspense fallback={<TokensPageFallback />}>
      <TokensPageInner initialFamily={initialFamily} />
    </Suspense>
  );
}

function TokensPageInner({ initialFamily }: TokensPageProps = {}) {
  const router = useRouter();
  const searchParams = useSearchParams();

  const familyParam = searchParams?.get("family") ?? null;
  const activeFamily: TokenFamily = useMemo(() => {
    if (initialFamily) return initialFamily;
    if (familyParam && FAMILY_BY_KEY[familyParam]) {
      return FAMILY_BY_KEY[familyParam].family;
    }
    return DEFAULT_FAMILY;
  }, [familyParam, initialFamily]);

  const handleSelectFamily = useCallback(
    (family: TokenFamily) => {
      const next = new URLSearchParams(searchParams?.toString() ?? "");
      next.set("family", family);
      router.replace(`/design-system/tokens?${next.toString()}`, {
        scroll: false,
      });
    },
    [router, searchParams],
  );

  return (
    <TooltipProvider delayDuration={120}>
      <div
        data-testid="tokens-page"
        className="flex min-h-0 flex-col md:-m-8 md:h-[calc(100vh-58px)] md:w-[calc(100%+4rem)] md:flex-row md:overflow-hidden"
      >
        <FamilySidebar activeFamily={activeFamily} onSelect={handleSelectFamily} />
        <main className="min-w-0 flex-1 md:overflow-y-auto">
          <TokenFamilyPanel family={activeFamily} />
        </main>
      </div>
    </TooltipProvider>
  );
}

function TokensPageFallback() {
  return (
    <div
      data-testid="tokens-page"
      className="flex min-h-0 items-center justify-center text-sm text-muted-foreground md:-m-8 md:h-[calc(100vh-58px)] md:w-[calc(100%+4rem)]"
    >
      Loading tokens…
    </div>
  );
}

// ---------- Sidebar ----------

interface FamilySidebarProps {
  activeFamily: TokenFamily;
  onSelect: (family: TokenFamily) => void;
}

/**
 * Left rail listing the 10 token families. On phone (<md) it collapses
 * to a sticky native `<select>` so it doesn't consume the viewport.
 */
function FamilySidebar({ activeFamily, onSelect }: FamilySidebarProps) {
  return (
    <aside
      data-testid="family-sidebar"
      className="border-b bg-card/40 px-3 py-3 md:w-60 md:shrink-0 md:border-r md:border-b-0 md:bg-transparent md:px-2 md:py-4"
      aria-label="Token families"
    >
      {/* Phone: native select */}
      <div className="md:hidden">
        <label
          htmlFor="family-select"
          className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground"
        >
          Family
        </label>
        <select
          id="family-select"
          value={activeFamily}
          onChange={(e) => onSelect(e.target.value as TokenFamily)}
          // Phase 17 / NEURA-530: ``min-h-11`` (44px) is the iOS hit-target
          // floor — the family switcher is the *only* way to change
          // families on phone, so it must always pass the tap test.
          className="mt-1 h-11 w-full rounded-md border bg-background px-2 text-base sm:text-sm"
        >
          {FAMILIES.map((f) => (
            <option key={f.family} value={f.family}>
              {f.label}
            </option>
          ))}
        </select>
      </div>

      {/* Tablet+: vertical rail */}
      <ul className="hidden flex-col gap-0.5 md:flex" role="tablist">
        {FAMILIES.map((meta) => {
          const Icon = meta.icon;
          const isActive = meta.family === activeFamily;
          return (
            <li key={meta.family}>
              <button
                type="button"
                role="tab"
                aria-selected={isActive}
                aria-controls={`family-pane-${meta.family}`}
                onClick={() => onSelect(meta.family)}
                data-testid={`family-tab-${meta.family}`}
                className={cn(
                  "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm transition-colors",
                  isActive
                    ? "bg-accent text-foreground"
                    : "text-muted-foreground hover:bg-muted/50 hover:text-foreground",
                )}
              >
                <Icon className="size-3.5" aria-hidden />
                <span className="flex-1">{meta.label}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}

// ---------- Family panel ----------

interface TokenFamilyPanelProps {
  family: TokenFamily;
}

function TokenFamilyPanel({ family }: TokenFamilyPanelProps) {
  const meta = useMemo(() => getFamilyMeta(family), [family]);
  const { tokens, isLoading, error, mutate } = useTokens(family);
  const [search, setSearch] = useState("");
  const [createOpen, setCreateOpen] = useState(false);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return tokens;
    return tokens.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        (t.description ?? "").toLowerCase().includes(q),
    );
  }, [tokens, search]);

  // Group tokens by name prefix (split on `-`). Tokens with no prefix
  // land in the `_root` bucket which renders without a heading.
  const grouped = useMemo(() => {
    const buckets = new Map<string, Token[]>();
    for (const t of filtered) {
      const dashIdx = t.name.indexOf("-");
      const prefix = dashIdx > 0 ? t.name.slice(0, dashIdx) : "_root";
      const arr = buckets.get(prefix) ?? [];
      arr.push(t);
      buckets.set(prefix, arr);
    }
    return Array.from(buckets.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [filtered]);

  const handleCreated = useCallback(async () => {
    await mutate();
  }, [mutate]);

  return (
    <section
      id={`family-pane-${family}`}
      role="tabpanel"
      aria-labelledby={`family-tab-${family}`}
      className="flex flex-col gap-5 px-4 py-4 md:px-8 md:py-6"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold tracking-tight">{meta.label}</h2>
          <p className="mt-0.5 max-w-2xl text-xs text-muted-foreground">
            {meta.longBlurb}
          </p>
        </div>
        <Button
          type="button"
          onClick={() => setCreateOpen(true)}
          data-testid={`create-token-cta-${family}`}
          className="shrink-0"
        >
          <Plus className="mr-1 size-3.5" aria-hidden />
          New {meta.label.toLowerCase()} token
        </Button>
      </header>

      <div className="flex flex-wrap items-center gap-3">
        <Input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={`Filter ${meta.label.toLowerCase()} tokens…`}
          aria-label={`Filter tokens in family ${meta.label}`}
          // Phase 17: ``min-h-11`` on phone so the filter is reachable;
          // collapses to the original compact ``h-8`` on ``md+``.
          className="h-11 w-full max-w-xs text-base sm:h-8 sm:text-xs"
          data-testid={`family-pane-${family}-search`}
        />
        <div className="text-[11px] text-muted-foreground">
          showing <span className="font-mono">{filtered.length}</span> of{" "}
          <span className="font-mono">{tokens.length}</span>
        </div>
      </div>

      {error ? (
        <div
          role="alert"
          className="rounded-md border border-rose-500/40 bg-rose-500/5 px-3 py-2 text-xs text-rose-700"
        >
          Could not load tokens for <code>{family}</code>. The backend may be offline.
        </div>
      ) : null}

      {!isLoading && tokens.length === 0 ? (
        <div
          data-testid={`family-pane-${family}-empty`}
          className="rounded-md border border-dashed bg-muted/20 px-4 py-8 text-center"
        >
          <p className="text-sm text-muted-foreground">
            No {meta.label.toLowerCase()} tokens yet.
          </p>
          <Button
            type="button"
            variant="outline"
            className="mt-3"
            onClick={() => setCreateOpen(true)}
            data-testid={`create-token-empty-cta-${family}`}
          >
            <Plus className="mr-1 size-3.5" aria-hidden />
            Create the first one
          </Button>
        </div>
      ) : null}

      <div className="flex flex-col gap-6">
        {grouped.map(([prefix, group]) => (
          <div key={prefix} className="flex flex-col gap-3">
            {prefix !== "_root" ? (
              <h3 className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">
                {prefix}
              </h3>
            ) : null}
            <div
              data-testid={`family-pane-${family}-grid`}
              className={cn(
                "grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-3",
                isLoading && "opacity-60",
              )}
            >
              {group.map((token) => (
                <EditableTokenCard
                  key={token.id}
                  token={token}
                  onMutate={() => mutate()}
                />
              ))}
            </div>
          </div>
        ))}
      </div>

      <CreateTokenDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        family={family}
        onCreated={handleCreated}
      />
    </section>
  );
}
