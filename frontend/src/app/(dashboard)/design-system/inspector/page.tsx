/**
 * Inspector lens — index page.
 *
 * Surfaces the searchable component list with an empty-state CTA on
 * the right inviting the designer to pick a row. URL state: `?q=`
 * search.
 */
import { Suspense } from "react";

import { InspectorIndex } from "@/components/design-system/inspector/inspector-index";

export const dynamic = "force-dynamic";

export default function InspectorIndexPage() {
  return (
    <Suspense
      fallback={
        <div className="p-8 text-sm text-muted-foreground">
          Loading inspector…
        </div>
      }
    >
      <InspectorIndex />
    </Suspense>
  );
}
