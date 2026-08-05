"use client";

import Link from "next/link";
import { FolderKanban } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Team-scoped Linear kanban was removed in Phase D.
 * Direct users to project Issues / Board (GitHub Issues cache).
 */
export default function TeamBoardPage() {
  return (
    <div className="flex flex-col items-center justify-center gap-4 py-16 text-center">
      <div className="flex size-12 items-center justify-center rounded-full bg-muted">
        <FolderKanban className="size-6 text-muted-foreground" />
      </div>
      <div className="space-y-1">
        <h1 className="text-lg font-medium">Team Linear boards retired</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          Use a project&apos;s Issues or Board tab for GitHub Issues instead of
          Linear team boards.
        </p>
      </div>
      <Button asChild size="sm">
        <Link href="/projects">Go to projects</Link>
      </Button>
    </div>
  );
}
