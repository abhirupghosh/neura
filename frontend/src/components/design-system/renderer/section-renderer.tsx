/**
 * Render one section's component composition.
 *
 * Strategy:
 *   1. Fetch `section_full` via SWR using the slug (the screen_full only
 *      gives us the section's *base row*; the components live under
 *      `section_full.components[]`).
 *   2. Sort the junction rows by `position`.
 *   3. For each row, merge `component.default_props` with
 *      `props_override` (override wins) and dispatch through the
 *      registry.
 *   4. Render with the section header (name + slug + slot indicators)
 *      so the schema structure stays visible while a designer compares
 *      the rendered output to the data.
 */
"use client";

import { useSectionFull } from "@/lib/design-system/hooks";
import { cn } from "@/lib/utils";

import { mergeProps } from "./merge-props";
import { renderComponent, type RenderContext } from "./registry";
import type {
  ComponentRow,
  SectionComponentRow,
  SectionRow,
} from "./types";

interface SectionRendererProps {
  /** The section's base row from screen_full.sections[].section. */
  section: SectionRow;
  /** The junction's per-screen overrides (slot_name, props_override, …). */
  slotName?: string | null;
  /** Title prefix shown above the rendered section, e.g. "Section 1". */
  positionLabel?: string;
}

export function SectionRenderer({
  section,
  slotName,
  positionLabel,
}: SectionRendererProps) {
  const { data, isLoading, error } = useSectionFull(section.slug);

  return (
    <article
      data-renderer-section={section.slug}
      data-section-status={section.status}
      className="rounded-lg border bg-card p-4"
    >
      <header className="mb-3 flex items-baseline justify-between gap-3 border-b pb-2">
        <div className="flex items-baseline gap-2">
          {positionLabel ? (
            <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
              {positionLabel}
            </span>
          ) : null}
          <h3 className="text-sm font-semibold">{section.name}</h3>
          <code className="font-mono text-[11px] text-muted-foreground">
            {section.slug}
          </code>
        </div>
        <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
          {slotName ? <span>slot: {slotName}</span> : null}
          {section.shell_area ? <span>area: {section.shell_area}</span> : null}
          <span
            className={cn(
              "rounded-full px-1.5 py-0.5 font-mono",
              section.status === "approved"
                ? "bg-surface-success text-surface-success-foreground"
                : "bg-surface-warning text-surface-warning-foreground",
            )}
          >
            {section.status}
          </span>
        </div>
      </header>

      {isLoading ? (
        <p className="text-xs text-muted-foreground">Loading components…</p>
      ) : error ? (
        <p className="text-xs text-destructive">
          Failed to load section: {(error as Error).message}
        </p>
      ) : !data?.components || data.components.length === 0 ? (
        <p className="text-xs text-muted-foreground italic">
          (no components yet — section is structural only)
        </p>
      ) : (
        <SectionBody components={data.components as unknown as SectionComponentRow[]} />
      )}
    </article>
  );
}

function SectionBody({ components }: { components: SectionComponentRow[] }) {
  const sorted = components.toSorted((a, b) => a.position - b.position);
  return (
    <div className="flex flex-col gap-2">
      {sorted.map((row) => (
        <ComponentRow key={`${row.position}-${row.component.slug}`} row={row} />
      ))}
    </div>
  );
}

interface RenderedComponentProps {
  slug: string;
  mergedProps: Record<string, unknown>;
  ctx: RenderContext;
}

function RenderedComponent({ slug, mergedProps, ctx }: RenderedComponentProps) {
  return <>{renderComponent(slug, mergedProps, ctx)}</>;
}

function ComponentRow({ row }: { row: SectionComponentRow }) {
  const component: ComponentRow = row.component;
  const merged = mergeProps(component.default_props, row.props_override);
  const ctx: RenderContext = {
    slotName: row.slot_name,
    agentNotes: row.agent_notes,
  };
  return (
    <div
      data-renderer-component={component.slug}
      data-position={row.position}
      className="flex flex-col gap-1"
    >
      <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
        <span>#{row.position}</span>
        <code className="font-mono">{component.slug}</code>
        {row.slot_name ? <span>· slot: {row.slot_name}</span> : null}
        {row.agent_notes ? (
          <span title={row.agent_notes} className="italic">
            · agent_notes
          </span>
        ) : null}
      </div>
      <div>
        <RenderedComponent slug={component.slug} mergedProps={merged} ctx={ctx} />
      </div>
    </div>
  );
}
