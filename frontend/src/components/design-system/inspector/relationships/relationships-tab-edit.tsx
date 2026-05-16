/**
 * Editable Relationships tab — Phase 12 (NEURA-523).
 *
 * Dispatches to one of four junction editors based on the block kind:
 *
 *   - component → read-only "where this lives" (composition editing
 *                 happens from the parent section's Inspector)
 *   - section   → ``<SectionComponentsList>`` — components in this section
 *   - screen    → ``<ScreenSectionsList>``     — sections in this screen
 *   - flow      → ``<FlowPagesList>`` + ``<FlowFlowsList>`` stacked
 *
 * The data layer is SWR-backed (``useSectionFull`` / ``useScreenFull`` /
 * ``useFlowFull``). After each successful write the editor calls
 * ``mutate()`` on the underlying cache key so the list re-syncs without
 * a full reload.
 */
"use client";

import Link from "next/link";
import { ArrowRight, FileCode2, Tag } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  useFlowFull,
  useScreenFull,
  useSectionFull,
} from "@/lib/design-system/hooks";
import type {
  BlockKind,
  DSComponent,
  Flow,
  Page,
  Screen,
  Section,
} from "@/lib/design-system/types";

import {
  FlowFlowsList,
  type FlowFlowItem,
} from "./flow-flows-list";
import {
  FlowPagesList,
  type FlowPageItem,
} from "./flow-pages-list";
import {
  ScreenSectionsList,
  type ScreenSectionItem,
} from "./screen-sections-list";
import {
  SectionComponentsList,
  type SectionComponentItem,
} from "./section-components-list";

// Discriminated union — one branch per block kind.
export type RelationshipsTabBlock =
  | { kind: "component"; block: DSComponent }
  | { kind: "section"; block: Section }
  | { kind: "screen"; block: Screen }
  | { kind: "page"; block: Page }
  | { kind: "flow"; block: Flow };

interface RelationshipsTabEditProps {
  block: RelationshipsTabBlock;
}

export function RelationshipsTabEdit({ block }: RelationshipsTabEditProps) {
  switch (block.kind) {
    case "section":
      return <SectionRelationships section={block.block} />;
    case "screen":
      return <ScreenRelationships screen={block.block} />;
    case "flow":
      return <FlowRelationships flow={block.block} />;
    case "page":
      return <PageRelationships kind="page" />;
    case "component":
    default:
      return <ComponentRelationships component={block.block} />;
  }
}

// ---------------------------------------------------------------------------
// Component branch — read-only metadata + drill-through hints.
// ---------------------------------------------------------------------------

function ComponentRelationships({ component }: { component: DSComponent }) {
  const hasMeta =
    !!component.category ||
    (component.tags?.length ?? 0) > 0 ||
    !!component.component_path;

  return (
    <div
      className="flex flex-col gap-4"
      data-testid="inspector-tab-relationships"
    >
      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Where this lives
        </h3>
        {hasMeta ? (
          <ul className="flex flex-col gap-2 rounded-md border bg-background p-3 text-[13px]">
            {component.category ? (
              <li className="flex items-center gap-2">
                <Tag className="h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Category:</span>
                <Badge
                  variant="outline"
                  className="font-mono text-[10px] uppercase"
                >
                  {component.category}
                </Badge>
              </li>
            ) : null}
            {component.component_path ? (
              <li className="flex items-center gap-2">
                <FileCode2 className="h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Source path:</span>
                <code className="font-mono text-[11px]">
                  {component.component_path}
                </code>
              </li>
            ) : null}
            {component.tags && component.tags.length > 0 ? (
              <li className="flex items-start gap-2">
                <Tag className="mt-0.5 h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Tags:</span>
                <span className="flex flex-wrap gap-1">
                  {component.tags.map((t) => (
                    <Badge
                      key={t}
                      variant="outline"
                      className="font-mono text-[10px]"
                    >
                      {t}
                    </Badge>
                  ))}
                </span>
              </li>
            ) : null}
          </ul>
        ) : (
          <p className="text-xs text-muted-foreground italic">
            No category, path, or tags recorded on this row.
          </p>
        )}
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Edit composition
        </h3>
        <p className="rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
          To add this component to a section, open the section&apos;s Inspector
          and use the Relationships tab there.
        </p>
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Drill-throughs
        </h3>
        <ul className="flex flex-col gap-1">
          <li>
            <Link
              href={`/design-system/catalog?slug=${component.slug}`}
              className="group flex items-center justify-between rounded-md border bg-background px-3 py-2 text-[13px] hover:bg-muted/40"
            >
              <span>See in catalog</span>
              <ArrowRight className="h-3.5 w-3.5 text-muted-foreground group-hover:text-foreground" />
            </Link>
          </li>
          <li>
            <Link
              href={`/design-system/graph?focus=${component.slug}`}
              className="group flex items-center justify-between rounded-md border bg-background px-3 py-2 text-[13px] hover:bg-muted/40"
            >
              <span>Focus in graph</span>
              <ArrowRight className="h-3.5 w-3.5 text-muted-foreground group-hover:text-foreground" />
            </Link>
          </li>
        </ul>
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Section branch.
// ---------------------------------------------------------------------------

function SectionRelationships({ section }: { section: Section }) {
  const { data, isLoading, error, mutate } = useSectionFull(section.slug);

  const items: SectionComponentItem[] = (data?.components ?? [])
    .map((raw, idx) => normalizeSectionComponentRow(raw, idx))
    .filter((it): it is SectionComponentItem => it !== null);

  if (error) {
    return (
      <div
        className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        data-testid="inspector-tab-relationships"
      >
        Failed to load section relationships: {(error as Error).message}
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-4"
      data-testid="inspector-tab-relationships"
    >
      {isLoading && !data ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : (
        <SectionComponentsList
          sectionSlug={section.slug}
          items={items}
          onMutated={async () => {
            await mutate();
          }}
        />
      )}
    </div>
  );
}

function normalizeSectionComponentRow(
  raw: Record<string, unknown>,
  fallbackPos: number,
): SectionComponentItem | null {
  // Defensive — the materialized view is shipped with the junction ``id``
  // (Phase 12), but in case a stale prod is hit we synthesize one from
  // ``component_id`` so the list at least renders read-mostly.
  const id =
    (raw.id as string | undefined) ?? (raw.junction_id as string | undefined);
  const component = raw.component as
    | { id: string; slug: string; name: string }
    | undefined;
  if (!component || !id) return null;
  return {
    id,
    position: (raw.position as number | undefined) ?? fallbackPos + 1,
    slot_name: (raw.slot_name as string | null | undefined) ?? null,
    props_override:
      (raw.props_override as Record<string, unknown> | null | undefined) ??
      null,
    agent_notes: (raw.agent_notes as string | null | undefined) ?? null,
    component,
  };
}

// ---------------------------------------------------------------------------
// Screen branch.
// ---------------------------------------------------------------------------

function ScreenRelationships({ screen }: { screen: Screen }) {
  const { data, isLoading, error, mutate } = useScreenFull(screen.slug);

  const items: ScreenSectionItem[] = (data?.sections ?? [])
    .map((raw, idx) => normalizeScreenSectionRow(raw, idx))
    .filter((it): it is ScreenSectionItem => it !== null);

  if (error) {
    return (
      <div
        className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        data-testid="inspector-tab-relationships"
      >
        Failed to load screen relationships: {(error as Error).message}
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-4"
      data-testid="inspector-tab-relationships"
    >
      {isLoading && !data ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : (
        <ScreenSectionsList
          screenSlug={screen.slug}
          items={items}
          onMutated={async () => {
            await mutate();
          }}
        />
      )}
    </div>
  );
}

function normalizeScreenSectionRow(
  raw: Record<string, unknown>,
  fallbackPos: number,
): ScreenSectionItem | null {
  const id = raw.id as string | undefined;
  const section = raw.section as
    | { id: string; slug: string; name: string }
    | undefined;
  if (!section || !id) return null;
  return {
    id,
    position: (raw.position as number | undefined) ?? fallbackPos + 1,
    slot_name: (raw.slot_name as string | null | undefined) ?? null,
    shell_area:
      (raw.shell_area as ScreenSectionItem["shell_area"] | undefined) ?? null,
    props_override:
      (raw.props_override as Record<string, unknown> | null | undefined) ??
      null,
    section,
  };
}

// ---------------------------------------------------------------------------
// Flow branch — pages + child flows stacked.
// ---------------------------------------------------------------------------

function FlowRelationships({ flow }: { flow: Flow }) {
  const { data, isLoading, error, mutate } = useFlowFull(flow.slug);

  const pageItems: FlowPageItem[] = (data?.pages ?? [])
    .map((raw, idx) => normalizeFlowPageRow(raw, idx))
    .filter((it): it is FlowPageItem => it !== null);

  const childItems: FlowFlowItem[] = (data?.child_flows ?? [])
    .map((raw, idx) => normalizeFlowFlowRow(raw, idx))
    .filter((it): it is FlowFlowItem => it !== null);

  if (error) {
    return (
      <div
        className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        data-testid="inspector-tab-relationships"
      >
        Failed to load flow relationships: {(error as Error).message}
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-6"
      data-testid="inspector-tab-relationships"
    >
      {isLoading && !data ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : (
        <>
          <FlowPagesList
            flowSlug={flow.slug}
            items={pageItems}
            onMutated={async () => {
            await mutate();
          }}
          />
          <FlowFlowsList
            parentFlowSlug={flow.slug}
            items={childItems}
            onMutated={async () => {
            await mutate();
          }}
          />
        </>
      )}
    </div>
  );
}

function normalizeFlowPageRow(
  raw: Record<string, unknown>,
  fallbackPos: number,
): FlowPageItem | null {
  const id = raw.id as string | undefined;
  const page = raw.page as
    | { id: string; slug: string; name: string }
    | undefined;
  if (!page || !id) return null;
  return {
    id,
    position: (raw.position as number | undefined) ?? fallbackPos + 1,
    is_entry: Boolean(raw.is_entry),
    is_exit: Boolean(raw.is_exit),
    page,
  };
}

function normalizeFlowFlowRow(
  raw: Record<string, unknown>,
  fallbackPos: number,
): FlowFlowItem | null {
  const id = raw.id as string | undefined;
  const child = raw.child as
    | { id: string; slug: string; name: string }
    | undefined;
  if (!child || !id) return null;
  return {
    id,
    position: (raw.position as number | undefined) ?? fallbackPos + 1,
    branch_label: (raw.branch_label as string | null | undefined) ?? null,
    child,
  };
}

// ---------------------------------------------------------------------------
// Page branch — placeholder.
// ---------------------------------------------------------------------------

function PageRelationships({ kind }: { kind: BlockKind }) {
  return (
    <div
      className="flex flex-col gap-2"
      data-testid="inspector-tab-relationships"
    >
      <p className="rounded-md border border-dashed bg-muted/20 p-3 text-xs text-muted-foreground">
        {kind === "page"
          ? "Page-level composition (screens in this page) is edited from the page's own screens — open each screen's Inspector to add/remove sections."
          : "No composition editor for this block kind."}
      </p>
    </div>
  );
}
