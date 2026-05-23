/**
 * Mobile fallback for the Graph lens (Lens 5). Below Tailwind's `lg`
 * breakpoint (1024px) the desktop Cytoscape canvas does not mount —
 * instead, this component renders the same graph data as a searchable,
 * kind-grouped card list. Each card is a 44px-tall tap target that
 * navigates to the Inspector deep link for its block.
 *
 * Why a separate component (rather than a thin "stack the canvas
 * differently" CSS rewrite)? The canvas relies on layout math against
 * a fixed viewport, drag/hover/keyboard semantics, and a node-detail
 * side panel that can't fit on a phone. A card list mirrors the
 * underlying graph data (flows → pages → screens → sections →
 * components) faithfully while staying thumb-friendly.
 *
 * Phase 16, NEURA-529.
 */
"use client";

import * as React from "react";
import { useRouter } from "next/navigation";

import { MobileRowCard } from "@/components/design-system/mobile/mobile-row-card";
import { MobileSearchBar } from "@/components/design-system/mobile/mobile-search-bar";
import { Badge } from "@/components/ui/badge";

import { useGraphData } from "../data";
import { KIND_LABEL, ROW_ORDER, type EntityKind } from "../types";
import type { Component, Flow, Page, Screen, Section } from "../types";

interface MobileBlock {
  kind: EntityKind;
  slug: string;
  name: string;
  summary: string | null;
  status: string;
}

const KIND_BADGE_CLASS: Record<EntityKind, string> = {
  flow: "bg-violet-500/15 text-violet-700 dark:text-violet-300",
  page: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  screen: "bg-teal-500/15 text-teal-700 dark:text-teal-300",
  section: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  component: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
};

const STATUS_TONE: Record<string, string> = {
  draft: "bg-muted text-muted-foreground border-transparent",
  proposed:
    "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
  approved:
    "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  rejected:
    "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30",
  deprecated:
    "bg-zinc-500/15 text-zinc-600 dark:text-zinc-300 border-zinc-500/30",
};

function toMobileBlock(
  kind: EntityKind,
  row: Component | Section | Screen | Page | Flow,
): MobileBlock {
  const description =
    "description" in row ? (row.description ?? null) : null;
  return {
    kind,
    slug: row.slug,
    name: row.name,
    summary: description,
    status: row.status,
  };
}

interface GraphMobileListProps {
  /** Optional override for the navigation callback (defaults to next/router push). Useful for tests. */
  onNavigate?: (slug: string) => void;
}

export function GraphMobileList({ onNavigate }: GraphMobileListProps = {}) {
  const router = useRouter();
  const { data, error, isLoading } = useGraphData();
  const [query, setQuery] = React.useState("");

  const blocks = React.useMemo<MobileBlock[]>(() => {
    if (!data) return [];
    const out: MobileBlock[] = [];
    for (const f of data.flows ?? []) out.push(toMobileBlock("flow", f));
    for (const p of data.pages ?? []) out.push(toMobileBlock("page", p));
    for (const s of data.screens ?? []) out.push(toMobileBlock("screen", s));
    for (const s of data.sections ?? []) out.push(toMobileBlock("section", s));
    for (const c of data.components ?? []) out.push(toMobileBlock("component", c));
    return out;
  }, [data]);

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return blocks;
    return blocks.filter(
      (b) =>
        b.slug.toLowerCase().includes(q) ||
        b.name.toLowerCase().includes(q) ||
        (b.summary?.toLowerCase().includes(q) ?? false),
    );
  }, [blocks, query]);

  const grouped = React.useMemo(() => {
    const groups: Record<EntityKind, MobileBlock[]> = {
      flow: [],
      page: [],
      screen: [],
      section: [],
      component: [],
    };
    for (const b of filtered) groups[b.kind].push(b);
    for (const k of ROW_ORDER) groups[k].sort((a, b) => a.name.localeCompare(b.name));
    return groups;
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

  if (isLoading && !data) {
    return (
      <div
        className="flex flex-col gap-3"
        data-testid="graph-mobile-list"
        aria-busy="true"
      >
        <MobileSearchBar
          value={query}
          onChange={setQuery}
          placeholder="Search components, sections, screens…"
          testId="graph-mobile-search"
          ariaLabel="Search graph"
        />
        <p className="text-sm text-muted-foreground" data-testid="graph-mobile-loading">
          Loading design system…
        </p>
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="flex flex-col gap-3" data-testid="graph-mobile-list">
        <p className="text-sm text-destructive" data-testid="graph-mobile-error">
          Failed to load the graph. Try again in a moment.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="graph-mobile-list">
      <MobileSearchBar
        value={query}
        onChange={setQuery}
        placeholder="Search components, sections, screens…"
        testId="graph-mobile-search"
        ariaLabel="Search graph"
      />

      {filtered.length === 0 ? (
        <p
          className="rounded-md border border-dashed px-4 py-6 text-center text-sm text-muted-foreground"
          data-testid="graph-mobile-empty"
        >
          {query ? `No blocks match “${query}”.` : "No blocks to show."}
        </p>
      ) : null}

      {ROW_ORDER.map((kind) => {
        const rows = grouped[kind];
        if (!rows.length) return null;
        return (
          <section
            key={kind}
            className="flex flex-col gap-2"
            data-testid={`graph-mobile-section-${kind}`}
          >
            <header className="flex items-center justify-between gap-2 px-1">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {KIND_LABEL[kind]}
              </h2>
              <span
                className="text-xs text-muted-foreground"
                data-testid={`graph-mobile-section-${kind}-count`}
              >
                {rows.length}
              </span>
            </header>
            <ul className="flex flex-col gap-2">
              {rows.map((b) => (
                <li key={`${b.kind}-${b.slug}`}>
                  <MobileRowCard
                    kindLabel={kind}
                    name={b.name}
                    slug={b.slug}
                    summary={b.summary}
                    kindBadgeClass={KIND_BADGE_CLASS[kind]}
                    onClick={() => handleNavigate(b.slug)}
                    testId={`graph-mobile-card-${b.slug}`}
                    fields={[
                      {
                        label: "Status",
                        value: (
                          <Badge
                            variant="outline"
                            className={STATUS_TONE[b.status] ?? STATUS_TONE.draft}
                          >
                            {b.status}
                          </Badge>
                        ),
                      },
                    ]}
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
