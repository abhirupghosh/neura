"use client";

/**
 * Lens 6 — Docs.
 *
 * Two-pane shell:
 *   ┌─────────┬────────────────────────────────────────────┐
 *   │  TOC    │  Header                                    │
 *   │  (14)   │  ──────────────                             │
 *   │  jump   │  Section 1 (markdown + live preview)        │
 *   │  count  │  Section 2 …                                │
 *   └─────────┴────────────────────────────────────────────┘
 *
 * The page owns:
 *   - the scroll-spy IntersectionObserver (active TOC entry),
 *   - the smooth-scroll handler (TOC click → section ref),
 *   - the section search filter (toolbar input).
 *
 * It does NOT own:
 *   - markdown parsing → `Markdown` component,
 *   - live row fetching → `EmbeddedPreview` (uses SWR over `useHealth` +
 *     the fetcher),
 *   - fields table copy-name behavior → `FieldsTable`.
 */

import * as React from "react";

import { getSchemaDocs } from "@/lib/design-system/schema-docs";
import { useHealth } from "@/lib/design-system/hooks";

import { PageHeader } from "@/components/design-system/docs/page-header";
import { SectionBlock } from "@/components/design-system/docs/section-block";
import { buildTocEntries } from "@/components/design-system/docs/toc-entries";
import { TocSidebar } from "@/components/design-system/docs/toc-sidebar";

export default function DocsLensPage() {
  const docs = React.useMemo(() => getSchemaDocs(), []);
  const { data: health } = useHealth();

  // Stable list of tables in section order (1, 2, ..., 5.1, ..., 16).
  const tocEntries = React.useMemo(
    () => buildTocEntries(docs.tables),
    [docs.tables],
  );

  // Re-key tables by anchor id for direct lookup when rendering.
  const tablesByAnchor = React.useMemo(() => {
    const out: Record<string, (typeof docs.tables)[string]> = {};
    for (const entry of tocEntries) {
      out[entry.anchorId] = docs.tables[entry.tableName];
    }
    return out;
  }, [docs, tocEntries]);

  const [search, setSearch] = React.useState("");

  // Filter visible sections by name OR field name. We never hide a
  // section's siblings from the TOC just because they didn't match —
  // the TOC stays full so navigation context survives.
  const filteredEntries = React.useMemo(() => {
    if (!search.trim()) return tocEntries;
    const needle = search.toLowerCase().trim();
    return tocEntries.filter((entry) => {
      if (
        entry.display.toLowerCase().includes(needle) ||
        entry.tableName.toLowerCase().includes(needle)
      ) {
        return true;
      }
      const t = tablesByAnchor[entry.anchorId];
      return t.fields.some((f) =>
        f.field_name.toLowerCase().includes(needle),
      );
    });
  }, [tocEntries, tablesByAnchor, search]);

  // Refs to each section for smooth-scroll on TOC click.
  const sectionRefs = React.useRef<Record<string, HTMLElement | null>>({});
  const [activeAnchor, setActiveAnchor] = React.useState<string | null>(
    tocEntries[0]?.anchorId ?? null,
  );

  // Scroll-spy. We use a relatively tight rootMargin so a section
  // becomes "active" as its heading nears the top of the viewport,
  // matching the visual cue people expect from doc readers.
  React.useEffect(() => {
    const els = Object.entries(sectionRefs.current).filter(
      ([, el]) => el !== null,
    ) as [string, HTMLElement][];
    if (els.length === 0) return;

    const visible = new Map<string, number>();

    const obs = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = (entry.target as HTMLElement).id;
          if (entry.isIntersecting) {
            visible.set(id, entry.intersectionRatio);
          } else {
            visible.delete(id);
          }
        }
        // Pick the section with the largest visible ratio. Ties go to
        // the section earlier in the document so scrolling down feels
        // monotonic.
        if (visible.size > 0) {
          let bestId: string | null = null;
          let bestRatio = -1;
          for (const [id, ratio] of visible) {
            if (ratio > bestRatio) {
              bestId = id;
              bestRatio = ratio;
            }
          }
          if (bestId) setActiveAnchor(bestId);
        }
      },
      {
        // Top sentinel sits just under the layout topbar (57px).
        rootMargin: "-72px 0px -55% 0px",
        threshold: [0, 0.1, 0.25, 0.5, 0.75, 1],
      },
    );

    for (const [, el] of els) obs.observe(el);
    return () => obs.disconnect();
    // We deliberately rerun this when the filtered list changes so the
    // observer tracks the currently-visible section set.
  }, [filteredEntries]);

  // Handle anchor on initial load. Next.js doesn't natively
  // smooth-scroll to `#foo` after a client-only render, so we look at
  // the hash ourselves once the section refs are populated.
  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const hash = window.location.hash.replace(/^#/, "");
    if (!hash) return;
    // Two RAFs: the first lets the layout finish, the second lets the
    // intrinsic heights settle so scrollIntoView lands accurately.
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const el = sectionRefs.current[hash];
        if (el) {
          el.scrollIntoView({ behavior: "smooth", block: "start" });
          setActiveAnchor(hash);
        }
      });
    });
  }, []);

  const handleJump = React.useCallback((anchor: string) => {
    // Prefer the React-tracked ref, but fall back to document.getElementById
    // so the TOC stays responsive even if a ref callback hasn't run yet
    // (e.g. during the first paint after a filter change). Both targets
    // are the same DOM element when present.
    const el =
      sectionRefs.current[anchor] ??
      (typeof document !== "undefined"
        ? (document.getElementById(anchor) as HTMLElement | null)
        : null);
    setActiveAnchor(anchor);
    if (typeof window !== "undefined") {
      // Update the URL hash without forcing the browser to re-jump (which
      // would override our smooth scroll).
      window.history.replaceState(
        null,
        "",
        `${window.location.pathname}#${anchor}`,
      );
    }
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, []);

  const totalFields = React.useMemo(
    () =>
      tocEntries.reduce(
        (sum, e) => sum + (tablesByAnchor[e.anchorId]?.fields.length ?? 0),
        0,
      ),
    [tocEntries, tablesByAnchor],
  );

  const liveEntityCount = React.useMemo(() => {
    if (!health?.row_counts) return 0;
    return Object.values(health.row_counts).reduce(
      (a, b) => a + (typeof b === "number" ? b : 0),
      0,
    );
  }, [health]);

  // Negative margin yanks the page flush with the dashboard topbar so
  // the TOC can sit sticky right under it. Mirrors the layout shell
  // wrapping pattern used elsewhere in this surface. Scoped to `>=md`
  // so the phone path doesn't bleed past the dashboard's `p-4` padding
  // (which would create horizontal scroll).
  return (
    <div className="-m-4 flex min-h-[calc(100vh-57px)] flex-col md:-m-8 md:flex-row">
      <TocSidebar
        entries={tocEntries}
        rowCounts={health?.row_counts}
        activeAnchor={activeAnchor}
        onJump={handleJump}
      />

      <main className="min-w-0 flex-1 overflow-x-hidden">
        <div className="mx-auto max-w-[760px] px-4 py-6 md:px-10 md:py-10">
          <PageHeader
            schemaVersion={docs.schema_version}
            generatedAt={docs.generated_at}
            tableCount={tocEntries.length}
            fieldCount={totalFields}
            liveEntityCount={liveEntityCount}
            search={search}
            onSearchChange={setSearch}
          />

          {filteredEntries.length === 0 ? (
            <div
              data-testid="docs-no-results"
              className="my-10 rounded-xl border border-dashed bg-muted/20 px-6 py-10 text-center text-sm text-muted-foreground"
            >
              No sections or fields match{" "}
              <code className="font-mono text-foreground">
                &ldquo;{search}&rdquo;
              </code>
              .
            </div>
          ) : (
            filteredEntries.map((entry) => {
              const table = tablesByAnchor[entry.anchorId];
              if (!table) return null;
              return (
                <SectionBlock
                  key={entry.anchorId}
                  ref={(el) => {
                    sectionRefs.current[entry.anchorId] = el;
                  }}
                  table={table}
                  anchorId={entry.anchorId}
                />
              );
            })
          )}
        </div>
      </main>
    </div>
  );
}
