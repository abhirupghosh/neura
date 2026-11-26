"use client";

import Link from "next/link";
import { usePathname, useParams } from "next/navigation";
import { cn } from "@/lib/utils";

/**
 * Deployment-plane project tabs (project 029 / design unification wave 1).
 * Issues/PRs/Docs/Members stay routable for deep links; primary IA is
 * Pipeline | Work | Errors | Chat | Library | Settings.
 */
const TABS = [
  { label: "Pipeline", href: "pipeline" },
  { label: "Work", href: "work" },
  { label: "Errors", href: "errors" },
  { label: "Chat", href: "chat" },
  { label: "Library", href: "library" },
  { label: "Settings", href: "settings" },
];

export default function ProjectLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const params = useParams();
  const projectId = params.projectId as string;
  const base = `/projects/${projectId}`;
  const isFullBleed = pathname?.endsWith("/chat") ?? false;

  return (
    <div
      className={cn(
        "min-w-0 w-full",
        isFullBleed ? "flex h-full min-h-0 flex-col" : "space-y-4",
      )}
    >
      <nav
        className={cn(
          "flex max-w-full gap-1 overflow-x-auto border-b border-border-default bg-bg-surface",
          isFullBleed && "shrink-0",
        )}
      >
        {TABS.map((tab) => {
          const href = `${base}/${tab.href}`;
          const isActive =
            pathname === href || pathname.startsWith(href + "/");
          return (
            <Link
              key={tab.href}
              href={href}
              aria-current={isActive ? "page" : undefined}
              className={cn(
                "border-b-2 px-4 py-2 text-body-sm font-medium whitespace-nowrap transition-colors",
                isActive
                  ? "border-foreground text-text-primary"
                  : "border-transparent text-text-secondary hover:text-text-primary",
              )}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>
      {isFullBleed ? (
        <div className="min-h-0 flex-1 overflow-hidden">{children}</div>
      ) : (
        children
      )}
    </div>
  );
}
