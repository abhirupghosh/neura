/**
 * Detail page composition. Three-column responsive grid:
 *   [ left rail · center hero+actions · right tab panel ]
 * Under 1024px the left rail collapses to a slug-picker select.
 */
"use client";

import { useSearchParams } from "next/navigation";
import { useMemo } from "react";

import { Badge } from "@/components/ui/badge";
import {
  useComponent,
  useComponents,
  useDesignSystemConfig,
  usePrototypes,
} from "@/lib/design-system/hooks";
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
  const searchParams = useSearchParams();
  const initialTab = (searchParams?.get("tab") as TabKey) ?? "prose";

  const { data: component, isLoading, error } = useComponent(slug);
  const { data: prototypes } = usePrototypes(
    component ? "component" : null,
    component?.id ?? null,
  );
  const { data: config } = useDesignSystemConfig();
  const { data: allComponents } = useComponents();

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

  return (
    <InspectorToastProvider>
      <div className="-m-8 flex h-[calc(100vh-3.5rem)] flex-col">
        <SlugHeader component={component ?? null} slug={slug} />

        {/* Mobile slug picker (visible <1024px). */}
        <div className="block border-b px-4 py-2 lg:hidden">
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            Switch:
            <select
              value={slug}
              onChange={(e) => {
                window.location.href = `/design-system/inspector/${e.target.value}`;
              }}
              className="h-8 flex-1 rounded-md border border-input bg-background px-2 text-xs"
            >
              {mobileOptions.map((o) => (
                <option key={o.slug} value={o.slug}>
                  [{o.category}] {o.slug} — {o.name}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[220px_minmax(0,1fr)_360px]">
          {/* Left rail — collapses on mobile. */}
          <aside className="hidden h-full min-h-0 border-r lg:flex">
            <ComponentList activeSlug={slug} compact />
          </aside>

          {/* Center column — hero + promote bar. */}
          <section className="flex min-h-0 flex-col gap-3 overflow-y-auto p-4">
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
          </section>

          {/* Right rail — tabbed panel. */}
          <aside className="flex min-h-0 flex-col border-l">
            {component ? (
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
            )}
          </aside>
        </div>
      </div>
    </InspectorToastProvider>
  );
}
