"use client";

import { usePathname } from "next/navigation";
import { Sidebar } from "@/components/sidebar";
import { cn } from "@/lib/utils";

const FULL_BLEED_PATTERNS = [/\/chat(\/|$)/];

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname() ?? "";
  const isFullBleed = FULL_BLEED_PATTERNS.some((pattern) => pattern.test(pathname));

  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar />
      <main
        className={cn(
          "flex min-w-0 flex-1 flex-col",
          isFullBleed ? "overflow-hidden" : "overflow-y-auto p-6"
        )}
      >
        {children}
      </main>
    </div>
  );
}
