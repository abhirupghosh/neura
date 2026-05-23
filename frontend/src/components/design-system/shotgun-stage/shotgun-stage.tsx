/**
 * Top-level composition for the Shotgun main-stage route.
 *
 * Desktop ≥1280px: three columns — slim Inspector sidebar (~300px)
 * + main stage (rest). Below 1280px the sidebar collapses (the user
 * is presumed to be in tablet / mobile fallback geometry, which is
 * variant-card-first).
 *
 * The slim Inspector sidebar reads the same component data the
 * regular inspector route renders — using ``useComponent`` keeps the
 * SWR cache shared so navigation between the two routes is instant.
 */
"use client";

import { InspectorToastProvider } from "../inspector/toast";
import { useComponent } from "@/lib/design-system/hooks";

import { MainStage } from "./main-stage";
import { SlimInspectorSidebar } from "./slim-inspector-sidebar";

interface ShotgunStageProps {
  slug: string;
}

export function ShotgunStage({ slug }: ShotgunStageProps) {
  const { data: component, error } = useComponent(slug);

  return (
    <InspectorToastProvider>
      <div
        data-testid="shotgun-stage-root"
        className="-m-8 flex h-[calc(100vh-3.5rem)] min-h-0"
      >
        {/* Slim Inspector sidebar — desktop only (≥1280px). */}
        <div
          data-testid="shotgun-stage-sidebar-wrapper"
          className="hidden h-full min-h-0 w-[300px] shrink-0 xl:block"
        >
          <SlimInspectorSidebar component={component} slug={slug} />
        </div>

        <div
          data-testid="shotgun-stage-main-wrapper"
          className="flex h-full min-h-0 flex-1 flex-col"
        >
          {error ? (
            <div className="border-b border-destructive/40 bg-destructive/5 px-6 py-3 text-xs text-destructive">
              Failed to load <code className="font-mono">{slug}</code>:{" "}
              {(error as Error).message}
            </div>
          ) : null}

          <MainStage kind="component" slug={slug} />
        </div>
      </div>
    </InspectorToastProvider>
  );
}
