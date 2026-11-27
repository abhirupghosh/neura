"use client";

import { Fragment, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";

export const PRODUCTIVITY_TABS = [
  { href: "/productivity", label: "Overview" },
  { href: "/productivity/trends", label: "Trends" },
  { href: "/productivity/patterns", label: "Work patterns" },
  { href: "/productivity/repos", label: "Repos" },
  { href: "/productivity/questions", label: "Agent questions" },
  { href: "/productivity/output", label: "Output" },
  { href: "/productivity/efficiency", label: "Efficiency" },
  { href: "/productivity/prompts", label: "Prompts" },
  { href: "/productivity/sessions", label: "Sessions" },
] as const;

interface Props {
  /** Shared filter query carried across tabs (no leading `?`). */
  query: string;
}

export interface TabBox {
  left: number;
  width: number;
}

/**
 * Pixel offset, inside the visible row, where the last fully visible tab ends.
 * Null when every tab fits or nothing has been measured. A partial label past
 * this edge is covered so the row never ends on a cut-off word.
 */
export function lastFullTabEnd(
  tabs: readonly TabBox[],
  gap: number,
  scrollLeft: number,
  available: number,
  scrollWidth: number,
): number | null {
  if (available <= 0 || scrollWidth <= available + 1) return null;
  let used = 0;
  let end = 0;
  let any = false;
  for (const tab of tabs) {
    if (tab.width <= 0) continue;
    const right = tab.left + tab.width;
    if (right <= scrollLeft + 0.5) continue;
    if (tab.left < scrollLeft - 0.5) continue;
    const next = used === 0 ? tab.width : used + gap + tab.width;
    if (next > available + 0.5) break;
    used = next;
    end = right - scrollLeft;
    any = true;
  }
  if (!any || end >= available - 1) return null;
  return end;
}

function measureTabClip(el: HTMLElement): number | null {
  const gap = Number.parseFloat(getComputedStyle(el).columnGap || "0") || 0;
  const tabs = [...el.children]
    .filter((node): node is HTMLElement => node instanceof HTMLElement)
    .map((node) => ({ left: node.offsetLeft, width: node.offsetWidth }));
  return lastFullTabEnd(tabs, gap, el.scrollLeft, el.clientWidth, el.scrollWidth);
}

/** Tab strip under `/productivity`. One row. A phone scrolls that row inside the nav. */
export function ProductivityTabs({ query }: Props) {
  const pathname = usePathname();
  const scroller = useRef<HTMLElement>(null);
  const [clip, setClip] = useState<number | null>(null);
  const [expanded, setExpanded] = useState(false);

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const apply = () => setClip(measureTabClip(el));
    apply();
    const observer = new ResizeObserver(apply);
    observer.observe(el);
    el.addEventListener("scroll", apply, { passive: true });
    return () => {
      observer.disconnect();
      el.removeEventListener("scroll", apply);
    };
  }, []);

  function showMore() {
    const el = scroller.current;
    if (!el) return;
    const edge = el.scrollLeft + el.clientWidth;
    const next = [...el.children].find((node): node is HTMLElement => {
      if (!(node instanceof HTMLElement) || node.offsetWidth === 0) return false;
      return node.offsetLeft + node.offsetWidth > edge + 0.5;
    });
    el.scrollTo({ left: next ? next.offsetLeft : 0, behavior: "smooth" });
  }

  return (
    <div className="flex min-w-0 items-stretch border-b border-foreground/70">
      <div className="relative min-w-0 flex-1">
      <nav
        ref={scroller}
        aria-label="Productivity sections"
        className="flex items-center gap-x-1 overflow-x-auto overscroll-x-contain text-body-sm"
      >
        {PRODUCTIVITY_TABS.map((tab, index) => {
          const active = pathname === tab.href;
          return (
            <Fragment key={tab.href}>
              {expanded && (index === 3 || index === 6) ? (
                <span aria-hidden className="mx-1 hidden h-3 w-px shrink-0 bg-border md:block" />
              ) : null}
              <Link
                href={query ? `${tab.href}?${query}` : tab.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative inline-flex h-11 shrink-0 items-center justify-center rounded-md border border-foreground/70 bg-background px-3 text-sm whitespace-nowrap md:h-10",
                  "active:scale-[0.96] transition-ink duration-150",
                  index >= 3 && !expanded && "md:hidden",
                  active
                    ? "bg-foreground text-background"
                    : "text-foreground hover:bg-accent",
                )}
              >
                {tab.label}
              </Link>
            </Fragment>
          );
        })}
      </nav>
      {clip != null ? (
        <div
          aria-hidden
          data-testid="productivity-tab-clip"
          className="pointer-events-none absolute inset-y-0 right-0 left-var bg-background md:hidden"
          style={{ "--offset": `${clip}px` } as CSSProperties}
        />
      ) : null}
      </div>
      <button
        type="button"
        aria-label="More sections"
        aria-expanded={expanded}
        className="inline-flex h-11 shrink-0 items-center gap-1 rounded-md border border-foreground/70 bg-background px-3 text-sm font-medium text-foreground"
        onClick={() => {
          if (window.matchMedia("(min-width: 768px)").matches) {
            setExpanded((value) => !value);
            return;
          }
          showMore();
        }}
      >
        More
        <ChevronRight aria-hidden className="size-4" />
      </button>
    </div>
  );
}
