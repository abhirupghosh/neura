"use client";

import { Suspense } from "react";

import { TokensPage } from "@/components/design-system/tokens/tokens-page";

/**
 * Lens 3 — Tokens.
 *
 * Editable Token Library (Phase 11 / NEURA-522). The top-level layout
 * component lives in `components/design-system/tokens/tokens-page.tsx`
 * so it can be driven by Vitest directly. The route delegates to it
 * and wraps the tree in a Suspense boundary because `TokensPage`
 * consumes `useSearchParams`.
 */
export default function TokensLensPage() {
  return (
    <Suspense
      fallback={<div className="p-8 text-sm text-muted-foreground">Loading tokens…</div>}
    >
      <TokensPage />
    </Suspense>
  );
}
