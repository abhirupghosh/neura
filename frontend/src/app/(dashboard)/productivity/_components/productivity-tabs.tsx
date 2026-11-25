"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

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

/** Tab strip under `/productivity`; scrolls horizontally on narrow screens. */
export function ProductivityTabs({ query }: Props) {
  const pathname = usePathname();
  return (
    <nav
      aria-label="Productivity sections"
      className="-mx-1 flex items-center gap-1 overflow-x-auto border-b px-1 text-sm [scrollbar-width:none]"
    >
      {PRODUCTIVITY_TABS.map((tab) => {
        const active = pathname === tab.href;
        return (
          <Link
            key={tab.href}
            href={query ? `${tab.href}?${query}` : tab.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "relative inline-flex h-10 shrink-0 items-center justify-center rounded-t-md px-3 text-body-sm whitespace-nowrap",
              "active:scale-[0.96] transition-[color,transform] duration-150",
              active ? "text-foreground" : "text-muted-foreground hover:text-foreground/80",
            )}
          >
            {tab.label}
            <span
              aria-hidden
              className="absolute -bottom-px left-2 right-2 h-0.5 rounded-full bg-foreground transition-opacity duration-200"
              style={{ opacity: active ? 1 : 0 }}
            />
          </Link>
        );
      })}
    </nav>
  );
}
