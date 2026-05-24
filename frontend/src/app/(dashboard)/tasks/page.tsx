"use client";

import Link from "next/link";
import { ListTodo } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { BrowserTestsPanel } from "@/components/browser-test/browser-tests-panel";

// The legacy global kanban here used to hit `/api/tasks`, which was an
// in-memory placeholder. PR 2 of the tasks-linear-sync stack retired
// that endpoint; tasks now live under projects. The route stays
// reachable (it's linked from the sidebar) but the coding-tasks tab
// just nudges the user to open a project.

function CodingTasksContent() {
  return (
    <div className="flex flex-1 flex-col items-center justify-center py-12 text-center text-muted-foreground">
      <ListTodo className="mb-3 h-10 w-10 opacity-40" />
      <p className="text-sm">
        Tasks are scoped to a project. Open a project to create or manage
        tasks.
      </p>
      <Button variant="link" asChild className="mt-2">
        <Link href="/projects">Go to projects</Link>
      </Button>
    </div>
  );
}

export default function TasksPage() {
  return (
    <div className="flex h-full flex-col">
      <div className="pb-4">
        <h1 className="text-2xl font-bold">Tasks</h1>
        <p className="text-sm text-muted-foreground">
          Track work items and browser tests
        </p>
      </div>

      <Tabs defaultValue="tasks" className="flex flex-1 flex-col">
        <TabsList>
          <TabsTrigger value="tasks">Coding Tasks</TabsTrigger>
          <TabsTrigger value="browser-tests">Browser Tests</TabsTrigger>
        </TabsList>
        <TabsContent value="tasks" className="flex flex-1 flex-col">
          <CodingTasksContent />
        </TabsContent>
        <TabsContent value="browser-tests" className="flex-1">
          <BrowserTestsPanel />
        </TabsContent>
      </Tabs>
    </div>
  );
}
