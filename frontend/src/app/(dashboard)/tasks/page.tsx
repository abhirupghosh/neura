"use client";

import useSWR from "swr";
import { ListTodo, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { listTasks } from "@/lib/api";
import type { TaskResponse } from "@/lib/types";
import { BrowserTestsPanel } from "@/components/browser-test/browser-tests-panel";

const COLUMNS: { status: string; label: string; color: string }[] = [
  { status: "pending", label: "Pending", color: "bg-yellow-500/10 text-yellow-500" },
  { status: "in_progress", label: "In Progress", color: "bg-blue-500/10 text-blue-500" },
  { status: "completed", label: "Completed", color: "bg-green-500/10 text-green-500" },
];

function TaskCard({ task }: { task: TaskResponse }) {
  return (
    <Card className="mb-2">
      <CardContent className="py-3 space-y-2">
        <p className="text-sm font-medium">{task.title}</p>
        {task.description && (
          <p className="text-xs text-muted-foreground line-clamp-2">
            {task.description}
          </p>
        )}
        <div className="flex items-center gap-2 flex-wrap">
          {task.assigned_to && (
            <Badge variant="outline" className="text-xs">
              {task.assigned_to}
            </Badge>
          )}
          <span className="text-xs text-muted-foreground">
            {new Date(task.updated_at).toLocaleDateString()}
          </span>
        </div>
      </CardContent>
    </Card>
  );
}

function CodingTasksContent() {
  const { data: tasks } = useSWR<TaskResponse[]>("tasks", () => listTasks());

  const grouped = COLUMNS.map((col) => ({
    ...col,
    tasks: tasks?.filter((t) => t.status === col.status) || [],
  }));

  return (
    <>
      <div className="flex items-center justify-between pb-4">
        <div />
        <Button size="sm" disabled>
          <Plus className="mr-2 h-4 w-4" />
          New Task
        </Button>
      </div>

      {!tasks ? (
        <div className="py-12 text-center text-muted-foreground">
          Loading tasks...
        </div>
      ) : tasks.length === 0 ? (
        <div className="py-12 text-center text-muted-foreground">
          <ListTodo className="mx-auto mb-3 h-10 w-10 opacity-40" />
          <p>No tasks yet</p>
        </div>
      ) : (
        <div className="grid flex-1 grid-cols-3 gap-4 overflow-hidden">
          {grouped.map((col) => (
            <div key={col.status} className="flex flex-col overflow-hidden rounded-lg border bg-card">
              <div className="flex items-center gap-2 border-b px-4 py-3">
                <CardTitle className="text-sm font-semibold">
                  {col.label}
                </CardTitle>
                <Badge variant="secondary" className="text-xs">
                  {col.tasks.length}
                </Badge>
              </div>
              <ScrollArea className="flex-1 p-3">
                {col.tasks.map((task) => (
                  <TaskCard key={task.id} task={task} />
                ))}
                {col.tasks.length === 0 && (
                  <p className="py-8 text-center text-xs text-muted-foreground">
                    No tasks
                  </p>
                )}
              </ScrollArea>
            </div>
          ))}
        </div>
      )}
    </>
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

      <Tabs defaultValue="tasks" className="flex-1 flex flex-col">
        <TabsList>
          <TabsTrigger value="tasks">Coding Tasks</TabsTrigger>
          <TabsTrigger value="browser-tests">Browser Tests</TabsTrigger>
        </TabsList>
        <TabsContent value="tasks" className="flex-1 flex flex-col">
          <CodingTasksContent />
        </TabsContent>
        <TabsContent value="browser-tests" className="flex-1">
          <BrowserTestsPanel />
        </TabsContent>
      </Tabs>
    </div>
  );
}
