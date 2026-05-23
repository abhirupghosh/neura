/**
 * Inspector lens — detail page (`/design-system/inspector/[slug]`).
 *
 * Three-column responsive layout. Reads `slug` from the dynamic route
 * params and `?tab=` for the right-pane initial selection. Renders
 * inside the design-system layout, which provides the lens topbar.
 */
import { Suspense } from "react";

import { InspectorDetail } from "@/components/design-system/inspector/inspector-detail";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ slug: string }>;
}

export default async function InspectorSlugPage({ params }: PageProps) {
  const { slug } = await params;

  return (
    <Suspense
      fallback={
        <div className="p-8 text-sm text-muted-foreground">
          Loading {slug}…
        </div>
      }
    >
      <InspectorDetail slug={slug} />
    </Suspense>
  );
}
