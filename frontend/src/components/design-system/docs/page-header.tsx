"use client";

/**
 * Header for the Docs lens. Stays narrow because all the actionable
 * navigation lives in the left TOC; this is just the orientation strip
 * for new readers ("what version, when generated, how big is the
 * design system today").
 */

import { Activity, BookOpen, CalendarClock, Database } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

interface PageHeaderProps {
  schemaVersion: string;
  generatedAt: string;
  tableCount: number;
  fieldCount: number;
  liveEntityCount: number;
  /** Two-way bound section-name search; filters the TOC and content. */
  search: string;
  onSearchChange: (next: string) => void;
}

export function PageHeader({
  schemaVersion,
  generatedAt,
  tableCount,
  fieldCount,
  liveEntityCount,
  search,
  onSearchChange,
}: PageHeaderProps) {
  // Format the ISO timestamp as a readable date once. The schema-docs
  // build stamp doesn't include sub-second precision, so a naive Date
  // parse is enough.
  const generatedLabel = (() => {
    try {
      const d = new Date(generatedAt);
      return d.toLocaleDateString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
    } catch {
      return generatedAt;
    }
  })();

  return (
    <header className="border-b border-border/60 pb-6">
      <div className="flex flex-wrap items-baseline gap-3">
        <div className="flex items-center gap-2">
          <BookOpen className="h-5 w-5 text-muted-foreground" aria-hidden />
          <h1 className="text-3xl font-semibold tracking-tight">
            Design System Schema
          </h1>
        </div>
        <Badge
          variant="outline"
          className="border-primary/30 bg-primary/10 font-mono text-[11px] text-primary"
        >
          {schemaVersion}
        </Badge>
        <span className="ml-1 inline-flex items-center gap-1 text-xs text-muted-foreground">
          <CalendarClock className="h-3 w-3" aria-hidden />
          Generated {generatedLabel}
        </span>
      </div>

      <p className="mt-3 max-w-2xl text-[15px] leading-7 text-muted-foreground">
        The canonical reference for every table, column, and JSON shape in the
        design-system contract. Each section pairs the schema prose with the
        live rows currently indexed in the database — what the agent actually
        retrieves.
      </p>

      <div
        data-testid="docs-stats-strip"
        className="mt-5 flex flex-wrap items-center gap-2"
      >
        <Stat
          icon={<Database className="h-3.5 w-3.5" aria-hidden />}
          label="tables"
          value={tableCount}
        />
        <Stat
          icon={<BookOpen className="h-3.5 w-3.5" aria-hidden />}
          label="fields"
          value={fieldCount}
        />
        <Stat
          icon={<Activity className="h-3.5 w-3.5" aria-hidden />}
          label="live rows"
          value={liveEntityCount}
          tone="live"
        />
      </div>

      <div className="mt-5 max-w-md">
        <Input
          id="docs-section-search"
          data-testid="docs-section-search"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder="Search sections or fields…"
          aria-label="Search docs"
        />
      </div>
    </header>
  );
}

function Stat({
  icon,
  label,
  value,
  tone = "default",
}: {
  icon: React.ReactNode;
  label: string;
  value: number;
  tone?: "default" | "live";
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px]",
        tone === "live"
          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
          : "border-border bg-muted/40 text-foreground",
      )}
    >
      {icon}
      <strong className="font-semibold tabular-nums">{value.toLocaleString()}</strong>
      <span className="text-muted-foreground">{label}</span>
    </span>
  );
}
