"use client";

import Link from "next/link";
import { usePathname, useParams } from "next/navigation";
import { cn } from "@/lib/utils";

const TABS = [
  { label: "Board", href: "board" },
  { label: "Issues", href: "issues" },
  { label: "PRs", href: "prs" },
  { label: "Tasks", href: "tasks" },
  { label: "Sessions", href: "sessions" },
  { label: "Chat", href: "chat" },
  { label: "Library", href: "library" },
  { label: "Docs", href: "documents" },
  { label: "Members", href: "members" },
  { label: "Memories", href: "memories" },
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
    <div className={cn(isFullBleed ? "flex h-full min-h-0 flex-col" : "space-y-4")}>
      <nav className={cn("flex gap-1 border-b", isFullBleed && "shrink-0")}>
        {TABS.map((tab) => {
          const href = `${base}/${tab.href}`;
          const isActive =
            pathname === href || pathname.startsWith(href + "/");
          return (
            <Link
              key={tab.href}
              href={href}
              className={cn(
                "border-b-2 px-4 py-2 text-sm font-medium transition-colors",
                isActive
                  ? "border-primary text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground"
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
