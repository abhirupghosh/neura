"use client";

import { Suspense, useCallback, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { TooltipProvider } from "@/components/ui/tooltip";
import { TokenFamiliesRail } from "@/components/design-system/tokens/token-families-rail";
import { TokenFamilyPane } from "@/components/design-system/tokens/token-family-pane";
import {
  DEFAULT_FAMILY,
  FAMILIES,
  FAMILY_BY_KEY,
  getFamilyMeta,
} from "@/components/design-system/tokens/family-constants";
import { useTokenFamilies } from "@/lib/design-system/hooks";
import type { BlockStatus } from "@/lib/design-system/types";

/**
 * Lens 3 — Tokens.
 *
 * Two-column layout. The left rail lists the 10 canonical token
 * families. The right pane is the per-family view: schema docs, JSON
 * shape, expected fields, and a token grid that today renders
 * "awaiting first token" placeholders because `design_tokens` is empty.
 *
 * The lens reads `?family=<slug>` from the URL so designers can deep-link
 * directly into a family. Defaults to color.
 */
export default function TokensLensPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-muted-foreground">Loading tokens…</div>}>
      <TokensLensInner />
    </Suspense>
  );
}

function TokensLensInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  // Local cache of per-family counts so the rail badges update without
  // refetching once a pane has already loaded its data.
  const [counts, setCounts] = useState<Record<string, number>>({});

  const familyParam = searchParams?.get("family") ?? null;
  const activeFamily =
    familyParam && FAMILY_BY_KEY[familyParam] ? familyParam : DEFAULT_FAMILY;
  const activeMeta = getFamilyMeta(activeFamily);

  // The status filter lives in the layout's topbar today, but the lens
  // can read it from the URL too. Until the topbar wiring lands, this
  // pane respects `?status=approved` etc. Defaults to "all".
  const statusParam = searchParams?.get("status") ?? "all";
  const statusFilter: BlockStatus | "all" =
    statusParam === "draft" ||
    statusParam === "proposed" ||
    statusParam === "approved" ||
    statusParam === "rejected" ||
    statusParam === "deprecated"
      ? statusParam
      : "all";

  // Pull the list of seeded families from the backend (today returns []).
  const { data: seededList } = useTokenFamilies();
  const seeded = useMemo(() => new Set(seededList ?? []), [seededList]);

  const handleSelect = useCallback(
    (family: string) => {
      const next = new URLSearchParams(searchParams?.toString() ?? "");
      next.set("family", family);
      router.replace(`/design-system/tokens?${next.toString()}`, {
        scroll: false,
      });
    },
    [router, searchParams],
  );

  const onCount = useCallback((family: string, count: number) => {
    setCounts((prev) =>
      prev[family] === count ? prev : { ...prev, [family]: count },
    );
  }, []);

  return (
    <TooltipProvider delayDuration={120}>
      <div
        data-testid="tokens-lens"
        className="-m-8 flex h-[calc(100vh-58px)] min-h-0 w-[calc(100%+4rem)] overflow-hidden"
      >
        <TokenFamiliesRail
          active={activeFamily}
          counts={Object.fromEntries(
            FAMILIES.map((f) => [f.family, counts[f.family]]),
          )}
          seeded={seeded}
          onSelect={handleSelect}
        />
        <main className="min-w-0 flex-1 overflow-y-auto">
          <TokenFamilyPane
            key={activeFamily}
            meta={activeMeta}
            statusFilter={statusFilter}
            onCount={onCount}
          />
        </main>
      </div>
    </TooltipProvider>
  );
}
