"use client";

import Link from "next/link";
import { ListTodo } from "lucide-react";
import { Button } from "@/components/ui/button";

// Global tasks / browser-tests surface retired with the coding harness +
// browser-test product delete. Route stays reachable for old bookmarks;
// work items live under projects (Issues).

export default function TasksPage() {
  return (
    <div className="flex h-full flex-col">
      <div className="pb-4">
        <h1 className="text-2xl font-bold">Tasks</h1>
        <p className="text-sm text-muted-foreground">
          Work items are scoped to a project.
        </p>
      </div>

      <div className="flex flex-1 flex-col items-center justify-center py-12 text-center text-muted-foreground">
        <ListTodo className="mb-3 size-10 opacity-40" />
        <p className="text-sm">
          Open a project to create or manage issues and work items.
        </p>
        <Button variant="link" asChild className="mt-2">
          <Link href="/projects">Go to projects</Link>
        </Button>
      </div>
    </div>
  );
}
