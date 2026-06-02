/**
 * Detail page composition. Three-column responsive grid on desktop:
 *   [ left rail · center hero+actions · right tab panel ]
 *
 * Below Tailwind's `lg` breakpoint (1024px) the three columns collapse
 * into a vertical shadcn Tabs surface — Browse (left rail), Preview
 * (center), Details (right rail) — so phone users get every column
 * without the 3-col grid breaking down to a single squeezed strip.
 *
 * When the active workbench resource tab is host-owned (NEURA-544 code
 * views or NEURA-547 Storybook), `useInspectorActiveResourceBody` returns
 * a non-null override and we collapse the slug-bound layout in favour
 * of that body.
 */
"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo } from "react";

import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  useComponent,
  useComponents,
  useDesignSystemConfig,
  usePrototypes,
} from "@/lib/design-system/hooks";
import {
  InspectorResourceHost,
  useInspectorActiveResourceBody,
} from "@/components/design-system/workbench/inspector-resource-host";
import { useWorkbenchTabs } from "@/lib/design-system/workbench-tabs";
import { ComponentList } from "./component-list";
import { DetailTabs } from "./detail-tabs";
import { PromoteBar } from "./promote-bar";
import { RenditionHero } from "./rendition-hero";
import { SlugHeader } from "./slug-header";
import { InspectorToastProvider } from "./toast";

interface InspectorDetailProps {
  slug: string;
}

type TabKey = "prose" | "tokens" | "relationships" | "revisions" | "prototypes";

export function InspectorDetail({ slug }: InspectorDetailProps) {
  return (
    <Suspense fallback={<InspectorDetailFallback slug={slug} />}>
      <InspectorDetailInner slug={slug} />
    </Suspense>
  );
}

function InspectorDetailInner({ slug }: InspectorDetailProps) {
  const searchParams = useSearchParams();
  const initialTab = (searchParams?.get("tab") as TabKey) ?? "prose";

  const { data: component, isLoading, error } = useComponent(slug);
  const { data: prototypes } = usePrototypes(
    component ? "component" : null,
    component?.id ?? null,
  );
  const { data: config } = useDesignSystemConfig();
  const { data: allComponents } = useComponents();

  // NEURA-543: register this component as a resource tab in the
  // inspector workspace on mount. The store dedupes by `key`, so
  // navigating between slugs simply appends-then-activates rather
  // than duplicating entries. We register with the slug as a
  // provisional label and upgrade to the human name once the
  // component metadata loads.
  //
  // NEURA-547: when the user clicks "Open in Storybook" we register a
  // sibling tab with `kind: "storybook"` whose key is `sb:<slug>`. We
  // deliberately re-activate THIS component tab on mount so that
  // navigating back to /inspector/<slug> via the URL bar (or the
  // browser back button) restores the slug-bound view instead of
  // leaving the Storybook tab active from the prior session.
  const { open } = useWorkbenchTabs("inspector");
  useEffect(() => {
    open(
      {
        kind: "component",
        key: slug,
        label: component?.name ?? slug,
      },
      { activate: true },
    );
  }, [slug, component?.name, open]);

  // NEURA-544 + NEURA-547: kind-aware body override. When a host-owned tab
  // (code view or embedded Storybook) is active, the resource host
  // returns the dedicated surface; otherwise we render the standard
  // three-column slug layout below.
  const overrideBody = useInspectorActiveResourceBody();

  // Mobile slug picker options.
  const mobileOptions = useMemo(
    () =>
      (allComponents ?? []).map((c) => ({
        slug: c.slug,
        name: c.name,
        category: c.category ?? "uncategorised",
      })),
    [allComponents],
  );

  // Render-helpers for the three logical columns. Defined inline so each
  // surface (desktop 3-col grid OR mobile vertical tabs) renders the same
  // body without duplicating JSX.
  const browseColumn = (
    <div className="flex h-full min-h-0 flex-col">
      <ComponentList activeSlug={slug} compact />
    </div>
  );

  const centerColumn = (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
      {error ? (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
          Failed to load <code className="font-mono">{slug}</code>:{" "}
          {(error as Error).message}
        </div>
      ) : isLoading || !component ? (
        <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
          Loading <code className="ml-1 font-mono">{slug}</code>…
        </div>
      ) : (
        <>
          <RenditionHero
            component={component}
            prototypes={prototypes}
            storybookUrl={config?.storybook_url}
          />

          <PromoteBar component={component} />

          <footer className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
            <Badge variant="outline" className="font-mono text-[10px]">
              id: {component.id.slice(0, 8)}…
            </Badge>
            <span>·</span>
            <span>
              created by{" "}
              <span className="font-mono">
                {component.created_by ?? "unknown"}
              </span>
            </span>
          </footer>
        </>
      )}
    </div>
  );

  const detailsColumn = component ? (
    <DetailTabs
      component={component}
      prototypes={prototypes}
      defaultTab={initialTab}
    />
  ) : (
    <div className="flex flex-1 items-center justify-center p-4 text-xs text-muted-foreground">
      {error
        ? "Could not load component metadata."
        : "Loading component metadata…"}
    </div>
  );

  return (
    <InspectorToastProvider>
      {/*
       * NEURA-535: ``overflow-x-hidden`` here is a safety net so any
       * lingering wide child (CodeMirror, future shotgun affordances,
       * a one-off ``w-[800px]`` regression) clips at the Inspector
       * surface rather than producing a page-wide horizontal scroll.
       * The right rail already has ``min-w-0`` so legitimate content
       * still fits — this only catches mistakes.
       */}
      <div className="-m-8 flex h-[calc(100vh-3.5rem)] flex-col overflow-x-hidden">
        {/* NEURA-543: per-resource tab strip. Sits above the detail
            header so multiple components stay one click apart. */}
        <InspectorResourceHost />

        {overrideBody ? (
          <div
            data-testid="inspector-active-resource-override"
            className="flex min-h-0 flex-1 flex-col"
          >
            {overrideBody}
          </div>
        ) : (
          <>
            <SlugHeader component={component ?? null} slug={slug} />

            {/*
             * Mobile slug picker (visible <1024px).
             *
             * NEURA-533 item 8: the live audit caught the picker bar overflowing
             * its 320px viewport (`scrollWidth: 415`). The `[disclosure]
             * accordion — Accordion` row was the worst offender because it
             * concatenates `[category] slug — name` into a single
             * un-truncatable string. The `max-w-full` on the container and
             * the `min-w-0` on the `<select>` parent let the native widget
             * truncate the visible label without overflowing the viewport;
             * the full label is still selectable via the dropdown.
             */}
            <div className="block min-w-0 max-w-full overflow-hidden border-b px-4 py-2 lg:hidden">
              <label className="flex min-w-0 max-w-full items-center gap-2 text-xs text-muted-foreground">
                <span className="shrink-0">Switch:</span>
                <select
                  value={slug}
                  onChange={(e) => {
                    window.location.href = `/design-system/inspector/${e.target.value}`;
                  }}
                  className="h-8 min-w-0 max-w-full flex-1 truncate rounded-md border border-input bg-background px-2 text-xs"
                  data-testid="inspector-mobile-slug-picker"
                >
                  {mobileOptions.map((o) => (
                    <option key={o.slug} value={o.slug}>
                      [{o.category}] {o.slug}: {o.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {/*
             * Desktop: original 3-col grid. Hidden below `lg`.
             *
             * NEURA-535: each grid column needs `min-w-0` so its content can
             * shrink below its `min-content` width. Without it, wide
             * children (CodeMirror lines, ``shotgun-tab`` variant rows
             * inside the 360px right rail) blow the rail out, cascade up
             * to the page body, and produce horizontal scroll — which on
             * dashboard layouts manifests as the left edge of every label
             * being clipped (since the viewport is scrolled to the right).
             */}
            <div className="hidden min-h-0 flex-1 lg:grid lg:grid-cols-[220px_minmax(0,1fr)_360px]">
              <aside className="h-full min-h-0 min-w-0 border-r">
                {browseColumn}
              </aside>
              <section className="flex min-h-0 min-w-0 flex-col">
                {centerColumn}
              </section>
              <aside className="flex min-h-0 min-w-0 flex-col border-l">
                {detailsColumn}
              </aside>
            </div>

            {/* Mobile/tablet (<lg): vertical tabs across the same three columns. */}
            <div
              data-testid="inspector-mobile-tabs"
              className="flex min-h-0 flex-1 flex-col lg:hidden"
            >
              <Tabs defaultValue="preview" className="flex h-full min-h-0 flex-col">
                <div className="border-b px-3 pt-2">
                  <TabsList variant="line" className="flex w-full justify-start gap-1">
                    <TabsTrigger value="browse" data-testid="mobile-tab-browse">
                      Browse
                    </TabsTrigger>
                    <TabsTrigger value="preview" data-testid="mobile-tab-preview">
                      Preview
                    </TabsTrigger>
                    <TabsTrigger value="details" data-testid="mobile-tab-details">
                      Details
                    </TabsTrigger>
                  </TabsList>
                </div>

                <TabsContent
                  value="browse"
                  className="min-h-0 flex-1 overflow-y-auto p-3"
                >
                  {browseColumn}
                </TabsContent>
                <TabsContent
                  value="preview"
                  className="min-h-0 flex-1 overflow-y-auto"
                >
                  {centerColumn}
                </TabsContent>
                <TabsContent
                  value="details"
                  className="min-h-0 flex-1 overflow-y-auto"
                >
                  {detailsColumn}
                </TabsContent>
              </Tabs>
            </div>
          </>
        )}
      </div>
    </InspectorToastProvider>
  );
}

function InspectorDetailFallback({ slug }: InspectorDetailProps) {
  return (
    <div className="-m-8 flex h-[calc(100vh-3.5rem)] items-center justify-center text-sm text-muted-foreground">
      Loading {slug}…
    </div>
  );
}
