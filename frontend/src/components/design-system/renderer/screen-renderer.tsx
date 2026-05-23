/**
 * Top-level screen renderer.
 *
 * Layout:
 *   - Sections are grouped by `shell_area`. The junction's `shell_area`
 *     wins over the section's base `shell_area`; both fall back to
 *     `"main"`.
 *   - Within each area, sections are ordered by `position`.
 *   - Areas render in document order (header → sidebars/main → footer
 *     → modal) — matching `SHELL_AREA_ORDER`.
 *
 * The renderer is intentionally cautious: anything the API returns that
 * doesn't fit a known field is preserved in `data-` attributes so the
 * schema's shape stays visible during inspection.
 */
"use client";

import { Badge } from "@/components/ui/badge";
import type { ShellArea } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

import { SectionRenderer } from "./section-renderer";
import {
  DEFAULT_SHELL_AREA,
  SHELL_AREA_ORDER,
  type ScreenSectionRow,
  type SectionRow,
} from "./types";

/**
 * Canonical width the screen blocks are designed at. The skeleton-renderer
 * primitives (sections, components) are frozen to this width — making them
 * fluid would change the canonical artifacts. Instead we wrap the renderer
 * in a horizontally scrollable container on narrow viewports and surface a
 * "designed for {DESIGN_WIDTH_PX}" badge so the designer can pan/zoom.
 */
const DESIGN_WIDTH_PX = 1280;

interface ScreenRendererProps {
  /**
   * The `screen_full` payload. We type the relevant subset here rather
   * than pull in the looser `ScreenFull` (which is `Record<string,
   * unknown>[]` for sections).
   */
  screen: {
    slug: string;
    name: string;
    screen_position: string | null;
    status: string;
    when_used?: string | null;
    sections: ScreenSectionRow[];
  };
}

export function ScreenRenderer({ screen }: ScreenRendererProps) {
  const grouped = groupSectionsByArea(screen.sections);

  return (
    <div
      data-renderer-screen={screen.slug}
      data-screen-status={screen.status}
      className="flex flex-col gap-2"
    >
      {/* Mobile-only "designed for desktop" badge. Hidden on `>=lg`
          where the screen renders inside its native canvas. */}
      <div
        data-testid="screen-designed-for-badge"
        className="flex flex-wrap items-center gap-2 rounded-md border border-dashed bg-muted/30 px-3 py-2 text-[11px] text-muted-foreground lg:hidden"
      >
        <Badge variant="outline" className="font-mono text-[10px]">
          designed for {DESIGN_WIDTH_PX}px
        </Badge>
        <span>Pan horizontally to see the full canvas.</span>
      </div>

      {/* Horizontal-scroll wrapper. On `>=lg` the renderer fills its
          container; on narrower viewports we pin to the canonical
          design width and let the user swipe. The mobile-only minWidth
          is applied via a CSS variable + Tailwind arbitrary-value class
          so it disappears at the `lg` breakpoint without a JS hook. */}
      <div className="-mx-1 overflow-x-auto px-1 lg:overflow-visible lg:mx-0 lg:px-0">
        <div className="flex min-w-[1280px] flex-col gap-4 lg:min-w-0">
          {SHELL_AREA_ORDER.map((area) => {
            const rows = grouped.get(area) ?? [];
            if (rows.length === 0) return null;
            return <ShellAreaRegion key={area} area={area} rows={rows} />;
          })}

          {/* Defensive: if we encountered any unknown area, render it as
              a clearly-flagged region rather than dropping silently. */}
          {Array.from(grouped.entries())
            .filter(
              ([area]) =>
                !(SHELL_AREA_ORDER as readonly string[]).includes(
                  area as string,
                ),
            )
            .map(([area, rows]) => (
              <ShellAreaRegion key={`unknown-${area}`} area={area} rows={rows} />
            ))}
        </div>
      </div>
    </div>
  );
}

function ShellAreaRegion({
  area,
  rows,
}: {
  area: ShellArea | string;
  rows: ScreenSectionRow[];
}) {
  const sorted = [...rows].sort((a, b) => a.position - b.position);
  return (
    <section
      data-renderer-shell-area={area}
      className={cn(
        "rounded-md border bg-background/40 p-3",
        area === "header" && "bg-muted/30",
        area === "footer_bar" && "bg-muted/30",
        area === "modal" && "border-dashed",
      )}
    >
      <div className="mb-2 flex items-baseline justify-between border-b pb-1">
        <h4 className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
          shell_area · {area}
        </h4>
        <span className="text-[10px] text-muted-foreground">
          {sorted.length} section{sorted.length === 1 ? "" : "s"}
        </span>
      </div>
      <div className="flex flex-col gap-3">
        {sorted.map((row, idx) => (
          <SectionRenderer
            key={`${row.section.slug}-${row.position}`}
            section={row.section}
            slotName={row.slot_name}
            positionLabel={`§${idx + 1}`}
          />
        ))}
      </div>
    </section>
  );
}

/**
 * Group screen_full's section rows by their *effective* shell_area:
 * junction override wins, otherwise the section's own shell_area,
 * otherwise the default. Pure for unit-testability.
 */
export function groupSectionsByArea(
  rows: ScreenSectionRow[],
): Map<ShellArea | string, ScreenSectionRow[]> {
  const out = new Map<ShellArea | string, ScreenSectionRow[]>();
  for (const row of rows) {
    const effective: ShellArea | string =
      row.shell_area ?? row.section.shell_area ?? DEFAULT_SHELL_AREA;
    const bucket = out.get(effective);
    if (bucket) bucket.push(row);
    else out.set(effective, [row]);
  }
  return out;
}

/**
 * Subset of `SectionRow` the renderer touches. Exported so tests can
 * build minimal fixtures without dragging in the full backend shape.
 */
export type RendererSection = SectionRow;
