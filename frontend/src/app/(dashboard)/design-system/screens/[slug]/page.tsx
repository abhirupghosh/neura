/**
 * Screens lens — detail / preview page.
 *
 * Renders `screen_full` for the given slug through `ScreenRenderer`,
 * paired with a side-panel inspector that shows the raw JSON so an
 * agent / designer can verify what's being rendered against the
 * canonical schema row.
 */
import { Suspense } from "react";

import { ScreenPreview } from "@/components/design-system/screens/screen-preview";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ slug: string }>;
}

export default async function ScreenPreviewPage({ params }: PageProps) {
  const { slug } = await params;
  return (
    <Suspense
      fallback={
        <div className="p-8 text-sm text-muted-foreground">
          Loading {slug}…
        </div>
      }
    >
      <ScreenPreview slug={slug} />
    </Suspense>
  );
}
