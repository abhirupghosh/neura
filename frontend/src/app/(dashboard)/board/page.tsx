"use client";

import Link from "next/link";
import { FolderKanban } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Central board entry — Linear team boards were removed in Phase D.
 * Point users at projects, where Board/Issues use the GitHub Issues cache.
 */
export default function BoardPage() {
  return (
    <div className="flex flex-col items-center justify-center gap-4 py-16 text-center">
      <div className="flex size-12 items-center justify-center rounded-full bg-muted">
        <FolderKanban className="size-6 text-muted-foreground" />
      </div>
      <div className="space-y-1">
        <h1 className="text-lg font-medium">Boards live on projects</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          Issue tracking now uses GitHub Issues per project. Open a project and
          use its Board or Issues tab.
        </p>
      </div>
      <Button asChild size="sm">
        <Link href="/projects">Go to projects</Link>
      </Button>
    </div>
  );
}
