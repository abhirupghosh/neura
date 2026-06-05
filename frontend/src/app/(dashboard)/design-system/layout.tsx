"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { useHealth } from "@/lib/design-system/hooks";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import {
  WorkspaceTabs,
} from "@/components/design-system/workbench/workspace-tabs";
import { WORKSPACE_ENTRIES } from "@/components/design-system/workbench/workspace-entries";
import {
  WorkbenchUrlSync,
} from "@/components/design-system/workbench/workbench-url-sync";
import { resolveWorkspaceFromPath } from "@/components/design-system/workbench/workspace-path";

const STATUS_VALUES = [
  "all",
  "draft",
  "proposed",
  "approved",
  "rejected",
  "deprecated",
] as const;
type StatusFilter = (typeof STATUS_VALUES)[number];

export default function DesignSystemLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname() ?? "";
  const { data: health, error: healthError } = useHealth();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");

  const componentCount = health?.row_counts?.components ?? 0;
  const live = !!health?.ok;
  // NEURA-533 item 14: "offline" vs "rate-limited" are different states.
  const rateLimited =
    healthError instanceof DesignSystemFetchError && healthError.status === 429;

  const activeWorkspace = resolveWorkspaceFromPath(pathname);

  return (
    // NEURA-543: the workbench now uses a horizontal workspace strip
    // (below the header) plus the existing bottom tab-bar on mobile.
    // The desktop left rail introduced in NEURA-533 has been replaced
    // with this strip so the per-resource tab row underneath has room
    // to breathe.
    <div className="flex min-h-0 flex-col md:-m-6 md:h-[calc(100vh-0px)]">
      {/* Bind workbench-tabs store to ?tabs= / ?active= in the URL.
          Mounted inside the layout (a client component) so it re-runs
          on every route change. Renders nothing. */}
      <Suspense fallback={null}>
        <WorkbenchUrlSync />
      </Suspense>

      {/* ----- Header ----- */}
      <header className="flex flex-wrap items-center gap-3 border-b bg-background/95 px-4 py-3 md:flex-nowrap md:gap-4 md:px-6">
        <div className="flex items-baseline gap-3">
          <Link
            href="/design-system"
            className="text-lg font-semibold tracking-tight hover:underline"
          >
            Design System
          </Link>
          <span className="hidden text-xs text-muted-foreground sm:inline">
            Designer&apos;s IDE
          </span>
        </div>

        <div className="ml-auto flex items-center gap-3 md:order-last md:ml-auto">
          <Badge
            variant={live ? "default" : "outline"}
            data-testid="design-system-status-badge"
            data-status={live ? "live" : rateLimited ? "rate-limited" : "offline"}
            className={cn(
              "gap-1.5 px-2 py-1 text-[11px] font-medium",
              live
                ? "bg-surface-success text-surface-success-foreground hover:bg-surface-success"
                : rateLimited
                  ? "bg-surface-warning text-surface-warning-foreground"
                  : "text-muted-foreground",
            )}
            title={
              live
                ? `Connected — pool: ${health?.pool_status ?? "?"}`
                : rateLimited
                  ? "Rate-limited (HTTP 429). Backing off and retrying automatically."
                  : "Design-system DB not configured or unreachable"
            }
          >
            <span
              aria-hidden
              className={cn(
                "size-1.5 rounded-full",
                live
                  ? "animate-pulse bg-surface-success-foreground"
                  : rateLimited
                    ? "animate-pulse bg-surface-warning-foreground"
                    : "bg-muted-foreground",
              )}
            />
            {live
              ? `${componentCount} components`
              : rateLimited
                ? "rate-limited"
                : "offline"}
          </Badge>
        </div>

        <div className="order-3 w-full md:order-none md:ml-4 md:w-auto md:max-w-sm md:flex-1">
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search components, sections, screens, pages, flows…"
            aria-label="Global design-system search"
          />
        </div>

        <label className="order-4 flex items-center gap-2 text-xs text-muted-foreground md:order-none">
          <span>Status</span>
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value as StatusFilter)}
            className={cn(
              "h-8 rounded-md border border-input bg-background px-2 text-xs",
              "focus:outline-none focus:ring-2 focus:ring-ring",
            )}
          >
            {STATUS_VALUES.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
      </header>

      {/* ----- Workspace tab strip (desktop + tablet) -----
          Replaces the NEURA-533 left rail. Hidden below `md` where the
          legacy chip-bar takes over (designers on phone are used to
          its larger tap targets). */}
      <div className="hidden md:block">
        <WorkspaceTabs activeWorkspace={activeWorkspace} />
      </div>

      {/* ----- Mobile lens chip-bar (legacy) ----- */}
      <div
        className="relative shrink-0 border-b bg-muted/20 md:hidden"
        data-testid="design-system-lens-tabbar-container"
      >
        <nav
          aria-label="Design-system lenses (mobile)"
          data-testid="design-system-lens-tabbar"
          className={cn(
            "flex items-center gap-1.5 px-3 py-2",
            "snap-x snap-mandatory overflow-x-auto scroll-px-3 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
          )}
        >
          {WORKSPACE_ENTRIES.map((entry) => {
            const active =
              pathname === entry.href || pathname.startsWith(`${entry.href}/`);
            const Icon = entry.icon;
            return (
              <Link
                key={entry.href}
                href={entry.href}
                data-testid={`lens-tab-${entry.label.toLowerCase()}`}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "inline-flex h-9 shrink-0 snap-start items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors",
                  active
                    ? "border-foreground bg-foreground text-background"
                    : "border-input bg-background text-muted-foreground hover:bg-accent hover:text-foreground",
                )}
              >
                <Icon className="size-3.5" />
                <span>{entry.label}</span>
              </Link>
            );
          })}
        </nav>
        <div
          aria-hidden
          className="pointer-events-none absolute inset-y-0 left-0 w-6 bg-gradient-to-r from-muted/80 to-transparent"
        />
        <div
          aria-hidden
          className="pointer-events-none absolute inset-y-0 right-0 w-6 bg-gradient-to-l from-muted/80 to-transparent"
        />
      </div>

      {/* ----- Workbench surface -----
          The per-resource tab strip is rendered inside `{children}` by
          each workspace page (Phase 3 wires a `ResourceTabsHost` into
          the lenses that support multi-resource browsing). */}
      <div className="flex min-h-0 flex-1">
        <section
          data-testid="workbench-surface"
          className="flex min-w-0 flex-1 flex-col"
        >
          <div className="flex min-h-0 flex-1 flex-col p-4 md:overflow-y-auto md:p-8">
            {children}
          </div>
        </section>
      </div>
    </div>
  );
}
