"use client";

import { ArrowUpRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import { FAMILIES, FAMILY_BY_KEY, getFamilyMeta } from "./family-constants";

interface TokenFamiliesRailProps {
  /** Currently selected family slug. */
  active: string;
  /** Map of family → count (from `useTokensByFamily` aggregates). */
  counts: Record<string, number | undefined>;
  /** Set of families known to the backend (non-zero seed data). */
  seeded: Set<string>;
  /** Called when a family is picked. */
  onSelect: (family: string) => void;
}

/**
 * Family picker — responsive shell.
 *
 * - `>=md` — the original 240px sticky aside with descriptive rows.
 * - `<md`  — collapses to a sticky top selector bar (`<select>` plus
 *   the active-family icon + label preview) so the family list doesn't
 *   eat phone real estate. We use a native `<select>` rather than a
 *   bottom Sheet because there are only 10 entries and a native picker
 *   gives users their OS-default accessibility behavior for free.
 *
 * Both surfaces are kept in lockstep via the same `active` / `onSelect`
 * props, so the URL `?family=` param is the single source of truth and
 * deep-links keep working on every viewport.
 */
export function TokenFamiliesRail({
  active,
  counts,
  seeded,
  onSelect,
}: TokenFamiliesRailProps) {
  const activeMeta = FAMILY_BY_KEY[active] ?? getFamilyMeta(null);
  const ActiveIcon = activeMeta.icon;
  const activeCount = counts[active];
  const activeSeeded = seeded.has(active);

  return (
    <>
      {/* Mobile selector — sticky beneath the lens tabbar. Hidden at >=md. */}
      <div
        data-testid="token-families-mobile-select"
        className="sticky top-0 z-10 flex shrink-0 items-center gap-2 border-b bg-background px-4 py-2 md:hidden"
      >
        <span
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-foreground text-background"
          aria-hidden
        >
          <ActiveIcon className="h-3.5 w-3.5" />
        </span>
        <label htmlFor="token-family-mobile" className="sr-only">
          Pick a token family
        </label>
        <select
          id="token-family-mobile"
          value={active}
          onChange={(e) => onSelect(e.target.value)}
          data-testid="token-family-mobile-select"
          className={cn(
            "h-9 min-w-0 flex-1 rounded-md border border-input bg-background px-2 text-sm font-medium",
            "focus:outline-none focus:ring-2 focus:ring-ring",
          )}
        >
          {FAMILIES.map((meta) => {
            const c = counts[meta.family];
            return (
              <option key={meta.family} value={meta.family}>
                {meta.label}
                {typeof c === "number" ? ` (${c})` : ""}
              </option>
            );
          })}
        </select>
        <Badge
          variant="outline"
          className={cn(
            "h-7 shrink-0 px-2 font-mono text-[11px] tabular-nums",
            activeSeeded
              ? "border-emerald-500/40 text-emerald-600"
              : "border-muted-foreground/20 text-muted-foreground/60",
          )}
        >
          {activeCount ?? 0}
        </Badge>
      </div>

      <aside
        aria-label="Token families"
        className="sticky top-0 hidden h-full w-[240px] shrink-0 flex-col border-r bg-background/60 md:flex"
      >
      <header className="border-b px-4 pt-5 pb-3">
        <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
          Families
        </div>
        <h2 className="mt-1 text-sm font-medium leading-tight">
          The ten atoms of theme
        </h2>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
          Every visual primitive in the system lives in one of these
          tables.
        </p>
      </header>

      <nav className="flex-1 overflow-y-auto py-2">
        <ul className="flex flex-col">
          {FAMILIES.map((meta) => {
            const Icon = meta.icon;
            const isActive = meta.family === active;
            const count = counts[meta.family];
            const hasData = seeded.has(meta.family);
            return (
              <li key={meta.family}>
                <button
                  type="button"
                  aria-current={isActive ? "true" : undefined}
                  onClick={() => onSelect(meta.family)}
                  data-testid={`family-rail-${meta.family}`}
                  className={cn(
                    "group relative flex w-full items-center gap-3 border-l-2 px-4 py-2.5 text-left transition-colors",
                    isActive
                      ? "border-foreground bg-muted/60"
                      : "border-transparent hover:border-muted-foreground/40 hover:bg-muted/30",
                  )}
                >
                  <span
                    className={cn(
                      "flex h-7 w-7 shrink-0 items-center justify-center rounded-md",
                      isActive
                        ? "bg-foreground text-background"
                        : "bg-muted text-muted-foreground group-hover:text-foreground",
                    )}
                  >
                    <Icon className="h-3.5 w-3.5" aria-hidden />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 text-sm font-medium leading-tight">
                      <span className="truncate">{meta.label}</span>
                      {isActive ? (
                        <ArrowUpRight className="h-3 w-3 text-muted-foreground" aria-hidden />
                      ) : null}
                    </div>
                    <div className="mt-0.5 truncate text-[11px] leading-tight text-muted-foreground">
                      {meta.blurb}
                    </div>
                  </div>
                  <Badge
                    variant="outline"
                    className={cn(
                      "h-5 shrink-0 px-1.5 font-mono text-[10px] tabular-nums",
                      hasData
                        ? "border-emerald-500/40 text-emerald-600"
                        : "border-muted-foreground/20 text-muted-foreground/60",
                    )}
                    title={hasData ? `${count ?? 0} tokens` : "Awaiting first token"}
                  >
                    {count ?? 0}
                  </Badge>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>

      <footer className="border-t px-4 py-3 text-[11px] leading-relaxed text-muted-foreground">
        <div className="font-medium text-foreground/80">design_tokens</div>
        <p className="mt-1">
          Postgres source of truth. Read-only via{" "}
          <code className="font-mono">/api/design-system/tokens</code>.
        </p>
      </footer>
      </aside>
    </>
  );
}
