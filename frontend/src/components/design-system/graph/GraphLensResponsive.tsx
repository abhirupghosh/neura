/**
 * Responsive shell around `GraphLens`. Below Tailwind's `lg` breakpoint
 * (1024px) the heavy canvas + overlays are not rendered at all — we
 * surface a friendly card pointing at the Catalog grid instead. Above
 * `lg` the original `GraphLens` mounts unchanged, so desktop behavior
 * is byte-for-byte preserved.
 *
 * The `useBreakpoint` hook seeds with `"lg"` server-side, so the SSR'd
 * markup renders the canvas; on hydration we re-evaluate and swap to
 * the placeholder if needed. This avoids a desktop "flash of mobile".
 *
 * Phase 5, NEURA-507.
 */
"use client";

import { Network } from "lucide-react";

import { useBreakpoint } from "@/hooks/use-is-mobile";
import { MobileDesktopNotice } from "../mobile-desktop-notice";

import { GraphLens } from "./GraphLens";

const DESKTOP_BREAKPOINTS = new Set(["lg", "xl", "2xl"]);

export function GraphLensResponsive() {
  const breakpoint = useBreakpoint();
  const isDesktop = DESKTOP_BREAKPOINTS.has(breakpoint);

  if (!isDesktop) {
    return (
      <MobileDesktopNotice
        lensLabel="Graph"
        reason="The hierarchical graph relies on hover, click, and keyboard interactions that don't translate well to touch. Browse the design-system in card form via the Catalog grid instead."
        alternativeHref="/design-system/catalog"
        alternativeLabel="Open the Catalog grid"
        icon={Network}
        testId="graph-mobile-placeholder"
      />
    );
  }

  return <GraphLens />;
}
