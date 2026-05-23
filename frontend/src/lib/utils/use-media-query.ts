"use client";

/**
 * Minimal media-query hook (Phase 17 / NEURA-530).
 *
 * Returns ``true`` when the supplied CSS media query matches the current
 * viewport. Used by the design-system surfaces to swap between desktop
 * popovers and mobile bottom sheets without pulling in an additional dep.
 *
 * SSR-safe: returns ``false`` on the server (no ``window``) so the first
 * client render mirrors the server output and avoids hydration warnings.
 * Once mounted, the hook subscribes to the ``MediaQueryList`` so the
 * value reacts to viewport changes (orientation, devtools resize, etc.).
 *
 * The hook intentionally avoids ``window.matchMedia(query).matches`` at
 * read-time because some test environments (happy-dom, older jsdom)
 * don't ship the API. We feature-detect once on mount and bail out
 * cleanly if it isn't available.
 */

import { useEffect, useState } from "react";

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState<boolean>(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return undefined;
    }
    const mql = window.matchMedia(query);
    const update = () => setMatches(mql.matches);
    update();
    // ``addEventListener("change", ...)`` is the modern API. Older Safari
    // only exposes ``addListener``; we feature-detect both.
    if (typeof mql.addEventListener === "function") {
      mql.addEventListener("change", update);
      return () => mql.removeEventListener("change", update);
    }
    const legacy = mql as unknown as {
      addListener: (cb: () => void) => void;
      removeListener: (cb: () => void) => void;
    };
    legacy.addListener(update);
    return () => legacy.removeListener(update);
  }, [query]);

  return matches;
}

/**
 * Convenience helper for the Tailwind ``md`` breakpoint (768px). The
 * design-system mobile sweep treats ``<md`` as the phone/narrow-tablet
 * threshold where popovers become bottom sheets and grid rows stack.
 */
export function useIsMobile(): boolean {
  return !useMediaQuery("(min-width: 768px)");
}
