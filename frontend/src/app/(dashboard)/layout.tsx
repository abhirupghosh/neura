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
    <div className="flex min-h-dvh flex-col bg-bg-canvas md:h-dvh md:flex-row md:overflow-hidden md:overscroll-none">
      <Sidebar />
      <main
        className={cn(
          "flex min-h-0 min-w-0 flex-1 flex-col md:h-full",
          isFullBleed
            ? "bg-background md:overflow-hidden"
            : "px-4 py-6 md:overflow-y-auto md:overscroll-none md:px-8 md:py-8"
        )}
      >
        {children}
      </main>
    </div>
  );
}
