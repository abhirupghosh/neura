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
    <div className="-m-6 flex h-[calc(100vh-0px)] min-h-0 flex-col">
      {/* Topbar */}
      <header className="flex items-center gap-4 border-b bg-background/95 px-6 py-3">
        <div className="flex items-baseline gap-3">
          <Link
            href="/design-system"
            className="text-lg font-semibold tracking-tight hover:underline"
          >
            Design System
          </Link>
          <span className="text-xs text-muted-foreground">
            Designer&apos;s IDE
          </span>
        </div>

        <div className="ml-4 max-w-sm flex-1">
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search components, sections, screens, pages, flows…"
            aria-label="Global design-system search"
          />
        </div>

        <label className="flex items-center gap-2 text-xs text-muted-foreground">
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

        <div className="ml-auto flex items-center gap-3">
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
      </header>

      <div className="flex min-h-0 flex-1">
        {/* Left rail */}
        <nav
          aria-label="Design-system lenses"
          className="w-[220px] shrink-0 border-r bg-muted/20 px-3 py-4"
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

        {/* Children container */}
        <section className="min-w-0 flex-1 overflow-y-auto p-8">
          {children}
        </section>
      </div>
    </div>
  );
}
