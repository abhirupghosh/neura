/**
 * Screens lens — index page.
 *
 * Lists every screen in the design-system DB with a link to its skeleton
 * preview. The seed library is small (13 screens) so we render a flat
 * grid grouped by parent page, no search/filtering yet.
 */
import { Suspense } from "react";

import { ScreensIndex } from "@/components/design-system/screens/screens-index";

export const dynamic = "force-dynamic";

export default function ScreensIndexPage() {
  return (
    <Suspense
      fallback={
        <div className="p-8 text-sm text-muted-foreground">Loading screens…</div>
      }
    >
      <ScreensIndex />
    </Suspense>
  );
}
