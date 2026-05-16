"use client";

import { useSyncExternalStore } from "react";

/**
 * SSR-safe viewport breakpoint hooks.
 *
 * Implemented with `useSyncExternalStore` so that the initial render and every
 * subsequent re-render reflect the live `matchMedia` value without triggering
 * a follow-up `useEffect` re-render. The server snapshot is the most
 * conservative value (`false` / `null` / `"lg"`) since media queries can only
 * be evaluated in the browser; clients hydrate to the real value on mount.
 *
 * Breakpoints mirror Tailwind defaults:
 *   sm  640
 *   md  768
 *   lg  1024
 *   xl  1280
 *   2xl 1536
 *
 * See `frontend/src/components/pr-companion/diff/use-media-query.ts` for the
 * lower-level primitive this builds on.
 */

const BREAKPOINTS = {
  sm: 640,
  md: 768,
  lg: 1024,
  xl: 1280,
  "2xl": 1536,
} as const;

export type Breakpoint = keyof typeof BREAKPOINTS;

function subscribe(query: string): (callback: () => void) => () => void {
  return (callback) => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return () => {};
    }
    const mql = window.matchMedia(query);
    mql.addEventListener("change", callback);
    return () => mql.removeEventListener("change", callback);
  };
}

function getMatchSnapshot(query: string): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia(query).matches;
}

/**
 * `true` when the viewport is narrower than Tailwind's `md` breakpoint (768px).
 * Used to decide whether to render the sidebar rail or a hamburger Sheet.
 */
export function useIsMobile(): boolean {
  const query = `(max-width: ${BREAKPOINTS.md - 1}px)`;
  return useSyncExternalStore(
    subscribe(query),
    () => getMatchSnapshot(query),
    () => false
  );
}

/**
 * Returns the largest matching Tailwind breakpoint key for the current
 * viewport, or `"sm"` for viewports narrower than the `sm` breakpoint.
 *
 * SSR snapshot defaults to `"lg"` — desktop-first to avoid a "flash of
 * mobile" on the server-rendered HTML.
 */
export function useBreakpoint(): Breakpoint {
  const query2xl = `(min-width: ${BREAKPOINTS["2xl"]}px)`;
  const queryXl = `(min-width: ${BREAKPOINTS.xl}px)`;
  const queryLg = `(min-width: ${BREAKPOINTS.lg}px)`;
  const queryMd = `(min-width: ${BREAKPOINTS.md}px)`;
  const querySm = `(min-width: ${BREAKPOINTS.sm}px)`;

  const is2xl = useSyncExternalStore(
    subscribe(query2xl),
    () => getMatchSnapshot(query2xl),
    () => false
  );
  const isXl = useSyncExternalStore(
    subscribe(queryXl),
    () => getMatchSnapshot(queryXl),
    () => false
  );
  const isLg = useSyncExternalStore(
    subscribe(queryLg),
    () => getMatchSnapshot(queryLg),
    () => true
  );
  const isMd = useSyncExternalStore(
    subscribe(queryMd),
    () => getMatchSnapshot(queryMd),
    () => true
  );
  const isSm = useSyncExternalStore(
    subscribe(querySm),
    () => getMatchSnapshot(querySm),
    () => true
  );

  if (is2xl) return "2xl";
  if (isXl) return "xl";
  if (isLg) return "lg";
  if (isMd) return "md";
  if (isSm) return "sm";
  return "sm";
}
