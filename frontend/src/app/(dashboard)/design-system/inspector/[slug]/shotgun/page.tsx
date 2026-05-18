/**
 * Shotgun main-stage route (NEURA-534).
 *
 * `/design-system/inspector/[slug]/shotgun` — replaces the
 * right-rail Shotgun pane on the regular inspector route with a
 * canvas-sized variant grid. Shareable URL (the `?run=` query param
 * still picks a specific run history entry).
 *
 * Layout at ≥1280px: three columns — slim lens nav (provided by the
 * design-system layout) | slim Inspector sidebar | main stage.
 * Below 1280px the lens nav layout collapses on its own; we drop the
 * sidebar from the main stage view at ``md:`` so the variant grid /
 * mobile carousel can take the full remaining width.
 */
import { Suspense } from "react";

import { ShotgunStage } from "@/components/design-system/shotgun-stage/shotgun-stage";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ slug: string }>;
}

export default async function ShotgunMainStagePage({ params }: PageProps) {
  const { slug } = await params;
  return (
    <Suspense
      fallback={
        <div className="p-8 text-sm text-muted-foreground">
          Loading shotgun stage for {slug}…
        </div>
      }
    >
      <ShotgunStage slug={slug} />
    </Suspense>
  );
}
