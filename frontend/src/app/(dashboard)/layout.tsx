"use client";

import { usePathname } from "next/navigation";
import { Sidebar } from "@/components/sidebar";
import { cn } from "@/lib/utils";

const FULL_BLEED_PATTERNS = [
  /\/chat(\/|$)/,
  /\/transcripts(\/.*)?\/graph$/,
  // Reviews PR view: queue and PR scroll independently.
  /^\/reviews\/[^/]+\/[^/]+\/\d+$/,
];

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname() ?? "";
  const isFullBleed = FULL_BLEED_PATTERNS.some((pattern) => pattern.test(pathname));

  return (
    <div className="flex min-h-dvh flex-col md:h-dvh md:flex-row md:overflow-hidden">
      <Sidebar />
      <main
        className={cn(
          "flex min-w-0 flex-1 flex-col",
          isFullBleed
            ? "md:overflow-hidden"
            : "p-4 md:overflow-y-auto md:p-6"
        )}
      >
        {children}
      </main>
    </div>
  );
}
