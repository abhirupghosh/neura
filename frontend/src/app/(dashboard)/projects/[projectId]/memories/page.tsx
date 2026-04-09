"use client";

import { Brain } from "lucide-react";

export default function ProjectMemoriesPage() {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
      <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-primary/10">
        <Brain className="h-8 w-8 text-primary" />
      </div>
      <h3 className="text-lg font-medium">Project Memories</h3>
      <p className="mt-1 max-w-sm text-sm text-muted-foreground">
        Project-scoped memories are coming soon. Neura will store context,
        decisions, and knowledge specific to this project here.
      </p>
    </div>
  );
}
