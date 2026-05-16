"use client";

import { useSyncExternalStore } from "react";

/**
 * Tiny `matchMedia` hook for client-side responsive decisions.
 *
 * Implemented with `useSyncExternalStore` so the initial render and every
 * subsequent re-render match the live `matchMedia` value without triggering
 * a cascading `useEffect` re-render. The server snapshot is `false` since
 * media queries can only be evaluated in the browser.
 *
 * Used by the diff viewer to auto-switch to `unified` style below 900px.
 */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (callback) => {
      if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
        return () => {};
      }
      const mql = window.matchMedia(query);
      mql.addEventListener("change", callback);
      return () => mql.removeEventListener("change", callback);
    },
    () => {
      if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
        return false;
      }
      return window.matchMedia(query).matches;
    },
    () => false
  );
}
