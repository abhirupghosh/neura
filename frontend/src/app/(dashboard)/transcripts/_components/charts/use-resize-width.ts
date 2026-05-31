"use client";

/**
 * Tracks the host element's width via a single `ResizeObserver`.
 * Returns a ref + the latest measured width. Used by every custom
 * SVG chart so they stretch the available column width without
 * relying on Recharts' opaque container.
 */

import { useEffect, useRef, useState } from "react";

export function useResizeWidth(): { ref: React.RefObject<HTMLDivElement | null>; width: number } {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        // contentRect.width excludes padding/border; that matches
        // SVG's coord space if we render the SVG flush to the host.
        setWidth(entry.contentRect.width);
      }
    });
    ro.observe(el);
    setWidth(el.getBoundingClientRect().width);
    return () => ro.disconnect();
  }, []);

  return { ref, width };
}
