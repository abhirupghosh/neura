"use client";

import Link from "next/link";
import { FolderKanban } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Ticket-scoped Linear kanban was removed in Phase D.
 * Direct users to project Issues / Board (GitHub Issues cache).
 */
export default function TicketBoardPage() {
  return (
    <div className="flex flex-col items-center justify-center gap-4 py-16 text-center">
      <div className="flex size-12 items-center justify-center rounded-full bg-muted">
        <FolderKanban className="size-6 text-muted-foreground" />
      </div>
      <div className="space-y-1">
        <h1 className="text-lg font-medium">Ticket boards retired</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          Linear ticket boards are no longer used. Open a project and use
          Issues or Board for GitHub Issues.
        </p>
      </div>
      <Button asChild size="sm">
        <Link href="/projects">Go to projects</Link>
      </Button>
    </div>
  );
}
