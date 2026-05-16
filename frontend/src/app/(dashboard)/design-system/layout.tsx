"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import {
  BookOpen,
  GitBranch,
  LayoutGrid,
  Monitor,
  MousePointerClick,
  Palette,
  Table2,
  Workflow,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { useHealth } from "@/lib/design-system/hooks";

interface LensEntry {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

const LENSES: LensEntry[] = [
  { href: "/design-system/catalog", label: "Catalog", icon: LayoutGrid },
  { href: "/design-system/inspector", label: "Inspector", icon: MousePointerClick },
  { href: "/design-system/screens", label: "Screens", icon: Monitor },
  { href: "/design-system/tokens", label: "Tokens", icon: Palette },
  { href: "/design-system/sequences", label: "Sequences", icon: GitBranch },
  { href: "/design-system/graph", label: "Graph", icon: Workflow },
  { href: "/design-system/docs", label: "Docs", icon: BookOpen },
  { href: "/design-system/table", label: "Table", icon: Table2 },
];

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
  const { data: health } = useHealth();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");

  const componentCount = health?.row_counts?.components ?? 0;
  const live = !!health?.ok;

  return (
    // Outer negative margin only kicks in at `>=md` so phone viewports
    // don't bleed past the dashboard's `p-4` shell (which would cause
    // horizontal overflow). At `<md` the design-system surface lives
    // inside the dashboard padding and stretches naturally.
    <div className="flex min-h-0 flex-col md:-m-6 md:h-[calc(100vh-0px)]">
      {/* Topbar — wraps onto two lines at `<md` so search and status filter
          stack below the brand. `flex-wrap` + the `w-full md:flex-1` on
          the search input drive that layout. */}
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
            className={cn(
              "gap-1.5 px-2 py-1 text-[11px] font-medium",
              live
                ? "bg-emerald-500/10 text-emerald-600 hover:bg-emerald-500/15"
                : "text-muted-foreground",
            )}
            title={
              live
                ? `Connected — pool: ${health?.pool_status ?? "?"}`
                : "Design-system DB not configured or unreachable"
            }
          >
            <span
              aria-hidden
              className={cn(
                "size-1.5 rounded-full",
                live ? "animate-pulse bg-emerald-500" : "bg-muted-foreground",
              )}
            />
            {live ? `${componentCount} components` : "offline"}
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

      {/* Mobile lens tab-bar — scrollable horizontally so all 8 lenses
          stay one tap away. Active lens is anchored visually with a
          filled pill. Hidden on `>=md` where the desktop rail takes over. */}
      <nav
        aria-label="Design-system lenses (mobile)"
        data-testid="design-system-lens-tabbar"
        className={cn(
          // Tablet (iPad Mini, 768px) needs the chip-bar too: the global
          // Neura rail (~240px) + a 220px DS lens rail leaves the inspector
          // list a sub-300px column. Promote the chip-bar to <lg.
          "flex shrink-0 items-center gap-1.5 border-b bg-muted/20 px-3 py-2 lg:hidden",
          "overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
        )}
      >
        {LENSES.map((lens) => {
          const active =
            pathname === lens.href || pathname.startsWith(`${lens.href}/`);
          const Icon = lens.icon;
          return (
            <Link
              key={lens.href}
              href={lens.href}
              data-testid={`lens-tab-${lens.label.toLowerCase()}`}
              aria-current={active ? "page" : undefined}
              className={cn(
                // ≥36px tap target.
                "inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors",
                active
                  ? "border-foreground bg-foreground text-background"
                  : "border-input bg-background text-muted-foreground hover:bg-accent hover:text-foreground",
              )}
            >
              <Icon className="h-3.5 w-3.5" />
              <span>{lens.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="flex min-h-0 flex-1">
        {/* Desktop left rail — unchanged at `>=md`. Hidden on phone where
            the tab-bar above takes over. */}
        <nav
          aria-label="Design-system lenses"
          className="hidden w-[220px] shrink-0 border-r bg-muted/20 px-3 py-4 lg:block"
        >
          <ul className="flex flex-col gap-0.5">
            {LENSES.map((lens) => {
              const active =
                pathname === lens.href || pathname.startsWith(`${lens.href}/`);
              const Icon = lens.icon;
              return (
                <li key={lens.href}>
                  <Link
                    href={lens.href}
                    className={cn(
                      "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
                      active
                        ? "bg-background font-medium text-foreground shadow-sm"
                        : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
                    )}
                  >
                    <Icon className="h-4 w-4" />
                    <span>{lens.label}</span>
                  </Link>
                </li>
              );
            })}
          </ul>

          <div className="mt-6 px-3 text-[10px] uppercase tracking-wider text-muted-foreground">
            Foundation
          </div>
          <ul className="mt-1 px-3 text-xs text-muted-foreground">
            <li>
              <code className="font-mono">/api/design-system/*</code>
            </li>
            <li className="mt-0.5">
              <span>SWR hooks &middot; types &middot; schema-docs</span>
            </li>
          </ul>
        </nav>

        {/* Children container — phone gets a comfortable `p-4`,
            tablet+ gets the original `p-8`. Lens pages that need to
            escape this padding (Tokens, Docs) do so via their own
            `md:-m-…` classes scoped to `>=md`. */}
        <section className="min-w-0 flex-1 p-4 md:overflow-y-auto md:p-8">
          {children}
        </section>
      </div>
    </div>
  );
}
