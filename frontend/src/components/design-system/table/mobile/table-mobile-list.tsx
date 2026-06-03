/**
 * Mobile fallback for the Table lens (Lens 7). Below Tailwind's `md`
 * breakpoint (768px) the dense, sortable, multi-column desktop grid is
 * unusable on a phone. We surface the same row data as a kind-grouped
 * card list — each card stacks the column-equivalents (status, category,
 * version, updated_at, …) as label/value pairs, and the whole card is
 * a 44px-tall tap target that opens the Inspector deep link.
 *
 * Phase 16, NEURA-529.
 */
"use client";

import * as React from "react";
import { useRouter } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { MobileRowCard } from "@/components/design-system/mobile/mobile-row-card";
import { MobileSearchBar } from "@/components/design-system/mobile/mobile-search-bar";
import { cn } from "@/lib/utils";
import type {
  ActionSequence,
  DSComponent,
  Flow,
  Page,
  Screen,
  Section,
} from "@/lib/design-system/types";

import {
  useComponents,
  useFlows,
  usePages,
  useScreens,
  useSections,
  useSequences,
} from "@/lib/design-system/hooks";
import {
  CATEGORY_CHIP_CLASS,
  STATUS_BADGE_CLASS,
  relativeTime,
} from "../utils";

type AnyBlock =
  | DSComponent
  | Section
  | Screen
  | Page
  | Flow
  | ActionSequence;

interface MobileTableRow {
  kind: "components" | "sections" | "screens" | "pages" | "flows" | "sequences";
  kindSingularLabel: string;
  slug: string;
  name: string;
  summary: string | null;
  status: string;
  /** Additional label/value pairs for the card body. */
  fields: Array<{ label: string; value: React.ReactNode }>;
}

const KIND_BADGE_CLASS: Record<MobileTableRow["kind"], string> = {
  components: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  sections: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  screens: "bg-teal-500/15 text-teal-700 dark:text-teal-300",
  pages: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  flows: "bg-violet-500/15 text-violet-700 dark:text-violet-300",
  sequences: "bg-pink-500/15 text-pink-700 dark:text-pink-300",
};

const KIND_GROUP_LABEL: Record<MobileTableRow["kind"], string> = {
  components: "Components",
  sections: "Sections",
  screens: "Screens",
  pages: "Pages",
  flows: "Flows",
  sequences: "Sequences",
};

const KIND_SINGULAR: Record<MobileTableRow["kind"], string> = {
  components: "component",
  sections: "section",
  screens: "screen",
  pages: "page",
  flows: "flow",
  sequences: "sequence",
};

const KIND_ORDER: MobileTableRow["kind"][] = [
  "components",
  "sections",
  "screens",
  "pages",
  "flows",
  "sequences",
];

function getDescription(block: AnyBlock): string | null {
  if ("description" in block && block.description) return block.description;
  return null;
}

function statusBadge(status: string) {
  return (
    <Badge
      variant="outline"
      className={cn(
        STATUS_BADGE_CLASS[status as keyof typeof STATUS_BADGE_CLASS] ??
          STATUS_BADGE_CLASS.draft,
      )}
    >
      {status}
    </Badge>
  );
}

function buildComponentRow(c: DSComponent): MobileTableRow {
  return {
    kind: "components",
    kindSingularLabel: KIND_SINGULAR.components,
    slug: c.slug,
    name: c.name,
    summary: c.description,
    status: c.status,
    fields: [
      { label: "Status", value: statusBadge(c.status) },
      {
        label: "Category",
        value: c.category ? (
          <span
            className={cn(
              "inline-flex items-center rounded-md px-2 py-0.5 text-[10px] font-medium",
              CATEGORY_CHIP_CLASS[c.category] ??
                "bg-muted text-muted-foreground",
            )}
          >
            {c.category.replace(/_/g, " ")}
          </span>
        ) : (
          <span className="text-muted-foreground/60">-</span>
        ),
      },
      { label: "Version", value: `v${c.version}` },
      { label: "Updated", value: relativeTime(c.updated_at) },
    ],
  };
}

function buildBaseRow(
  kind: MobileTableRow["kind"],
  row: Section | Screen | Page | Flow | ActionSequence,
): MobileTableRow {
  return {
    kind,
    kindSingularLabel: KIND_SINGULAR[kind],
    slug: row.slug,
    name: row.name,
    summary: getDescription(row as AnyBlock),
    status: row.status,
    fields: [
      { label: "Status", value: statusBadge(row.status) },
      { label: "Version", value: `v${row.version}` },
      { label: "Updated", value: relativeTime(row.updated_at) },
    ],
  };
}

interface TableMobileListProps {
  onNavigate?: (slug: string) => void;
}

export function TableMobileList({ onNavigate }: TableMobileListProps = {}) {
  const router = useRouter();
  const [query, setQuery] = React.useState("");

  const components = useComponents();
  const sections = useSections();
  const screens = useScreens();
  const pages = usePages();
  const flows = useFlows();
  const sequences = useSequences();

  const isLoading =
    components.isLoading ||
    sections.isLoading ||
    screens.isLoading ||
    pages.isLoading ||
    flows.isLoading ||
    sequences.isLoading;
  const error =
    components.error ||
    sections.error ||
    screens.error ||
    pages.error ||
    flows.error ||
    sequences.error;

  const rows = React.useMemo<MobileTableRow[]>(() => {
    const out: MobileTableRow[] = [];
    for (const c of components.data ?? []) out.push(buildComponentRow(c));
    for (const s of sections.data ?? []) out.push(buildBaseRow("sections", s));
    for (const s of screens.data ?? []) out.push(buildBaseRow("screens", s));
    for (const p of pages.data ?? []) out.push(buildBaseRow("pages", p));
    for (const f of flows.data ?? []) out.push(buildBaseRow("flows", f));
    for (const s of sequences.data ?? []) out.push(buildBaseRow("sequences", s));
    return out;
  }, [
    components.data,
    sections.data,
    screens.data,
    pages.data,
    flows.data,
    sequences.data,
  ]);

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter(
      (r) =>
        r.slug.toLowerCase().includes(q) ||
        r.name.toLowerCase().includes(q) ||
        (r.summary?.toLowerCase().includes(q) ?? false),
    );
  }, [rows, query]);

  const grouped = React.useMemo(() => {
    const out: Record<MobileTableRow["kind"], MobileTableRow[]> = {
      components: [],
      sections: [],
      screens: [],
      pages: [],
      flows: [],
      sequences: [],
    };
    for (const r of filtered) out[r.kind].push(r);
    for (const k of KIND_ORDER) out[k].sort((a, b) => a.name.localeCompare(b.name));
    return out;
  }, [filtered]);

  const handleNavigate = React.useCallback(
    (slug: string) => {
      if (onNavigate) {
        onNavigate(slug);
        return;
      }
      router.push(`/design-system/inspector/${slug}`);
    },
    [onNavigate, router],
  );

  if (isLoading && rows.length === 0) {
    return (
      <div
        className="flex flex-col gap-3"
        data-testid="table-mobile-list"
        aria-busy="true"
      >
        <MobileSearchBar
          value={query}
          onChange={setQuery}
          placeholder="Search rows…"
          testId="table-mobile-search"
          ariaLabel="Search table"
        />
        <p
          className="text-sm text-muted-foreground"
          data-testid="table-mobile-loading"
        >
          Loading rows…
        </p>
      </div>
    );
  }

  if (error && rows.length === 0) {
    return (
      <div className="flex flex-col gap-3" data-testid="table-mobile-list">
        <p
          className="text-sm text-destructive"
          data-testid="table-mobile-error"
        >
          Failed to load the table. Try again in a moment.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="table-mobile-list">
      <MobileSearchBar
        value={query}
        onChange={setQuery}
        placeholder="Search rows…"
        testId="table-mobile-search"
        ariaLabel="Search table"
      />

      {filtered.length === 0 ? (
        <p
          className="rounded-md border border-dashed px-4 py-6 text-center text-sm text-muted-foreground"
          data-testid="table-mobile-empty"
        >
          {query ? `No rows match “${query}”.` : "No rows to show."}
        </p>
      ) : null}

      {KIND_ORDER.map((kind) => {
        const rowsForKind = grouped[kind];
        if (!rowsForKind.length) return null;
        return (
          <section
            key={kind}
            className="flex flex-col gap-2"
            data-testid={`table-mobile-section-${kind}`}
          >
            <header className="flex items-center justify-between gap-2 px-1">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {KIND_GROUP_LABEL[kind]}
              </h2>
              <span
                className="text-xs text-muted-foreground"
                data-testid={`table-mobile-section-${kind}-count`}
              >
                {rowsForKind.length}
              </span>
            </header>
            <ul className="flex flex-col gap-2">
              {rowsForKind.map((r) => (
                <li key={`${r.kind}-${r.slug}`}>
                  <MobileRowCard
                    kindLabel={r.kindSingularLabel}
                    name={r.name}
                    slug={r.slug}
                    summary={r.summary}
                    kindBadgeClass={KIND_BADGE_CLASS[kind]}
                    onClick={() => handleNavigate(r.slug)}
                    fields={r.fields}
                    testId={`table-mobile-card-${r.slug}`}
                  />
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
