/**
 * Responsive shell around `GraphLens`. Below Tailwind's `lg` breakpoint
 * (1024px) the heavy canvas + overlays are not rendered at all — we
 * render a mobile-native card list (`GraphMobileList`) so designers can
 * still browse, search, and tap into the Inspector from a phone. Above
 * `lg` the original `GraphLens` mounts unchanged, so desktop behavior
 * is byte-for-byte preserved.
 *
 * The `useBreakpoint` hook seeds with `"lg"` server-side, so the SSR'd
 * markup renders the canvas; on hydration we re-evaluate and swap to
 * the mobile list if needed. This avoids a desktop "flash of mobile".
 *
 * Phase 5, NEURA-507. Mobile fallback rewritten in Phase 16, NEURA-529 —
 * replaced the `MobileDesktopNotice` placeholder with a real list.
 */
"use client";

import { Network } from "lucide-react";

import { useBreakpoint } from "@/hooks/use-is-mobile";

import { GraphLens } from "./GraphLens";
import { GraphMobileList } from "./mobile/graph-mobile-list";

const DESKTOP_BREAKPOINTS = new Set(["lg", "xl", "2xl"]);

export function GraphLensResponsive() {
  const breakpoint = useBreakpoint();
  const isDesktop = DESKTOP_BREAKPOINTS.has(breakpoint);

  if (!isDesktop) {
    return (
      <div
        className="flex h-full flex-col gap-3 overflow-y-auto p-4"
        data-testid="graph-mobile-shell"
      >
        <header className="flex flex-col gap-1">
          <div className="flex items-center gap-2 text-xs uppercase tracking-wide text-muted-foreground">
            <Network className="size-3.5" aria-hidden />
            <span>Lens 5 · Graph</span>
          </div>
          <h1 className="text-2xl font-semibold">Graph</h1>
          <p className="text-sm text-muted-foreground">
            Flows, pages, screens, sections, and components — browse the
            full hierarchy as cards. Tap any row to open it in the
            Inspector.
          </p>
        </header>
        <GraphMobileList />
      </div>
    );
  }

  return <GraphLens />;
}
