"use client";

import { useParams } from "next/navigation";
import useSWR from "swr";
import { ListTodo } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { CardTitle } from "@/components/ui/card";
import {
  listProjectTasks,
  type ProjectPageResponse,
  type ProjectTaskSummary,
} from "@/lib/api";

const COLUMNS: { status: string; label: string; color: string }[] = [
  { status: "pending", label: "Pending", color: "bg-surface-warning text-surface-warning-foreground" },
  { status: "in_progress", label: "In Progress", color: "bg-surface-info text-surface-info-foreground" },
  { status: "completed", label: "Completed", color: "bg-surface-success text-surface-success-foreground" },
];
const TASKS_PER_STATUS = 25;

function TaskCard({ task }: { task: ProjectTaskSummary }) {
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
          {task.assignee && (
            <Badge variant="outline" className="text-xs">
              {task.assignee}
            </Badge>
          )}
          <span className="text-xs text-muted-foreground">
            {task.updated_at
              ? new Date(task.updated_at).toLocaleDateString()
              : "No updates"}
          </span>
        </div>
      </CardContent>
    </Card>
  );
}

export default function ProjectTasksPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  const { data: columns, isLoading } = useSWR<
    Array<
      (typeof COLUMNS)[number] & {
        page: ProjectPageResponse<ProjectTaskSummary>;
      }
    >
  >(
    ["project-tasks", projectId, TASKS_PER_STATUS],
    async () => {
      const pages = await Promise.all(
        COLUMNS.map((col) =>
          listProjectTasks(projectId, {
            per_page: TASKS_PER_STATUS,
            status: col.status,
            view: "summary",
          }),
        ),
      );
      return COLUMNS.map((col, index) => ({
        ...col,
        page: pages[index],
      }));
    }
  );

  if (isLoading) {
    return (
      <div className="space-y-3">
        {[1, 2, 3].map((i) => (
          <div
            key={i}
            className="h-20 animate-pulse rounded-lg border bg-muted"
          />
        ))}
      </div>
    );
  }

  const totalTasks = columns?.reduce((sum, col) => sum + col.page.total, 0) ?? 0;

  if (!columns || totalTasks === 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
        <ListTodo className="mb-4 size-12 text-muted-foreground" />
        <h3 className="text-lg font-medium">No tasks yet</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Create a task to start tracking work in this project.
        </p>
      </div>
    );
  }

  return (
    <div className="grid flex-1 grid-cols-3 gap-4 overflow-hidden">
      {columns.map((col) => (
        <div
          key={col.status}
          className="flex flex-col overflow-hidden rounded-lg border bg-card"
        >
          <div className="flex items-center gap-2 border-b px-4 py-3">
            <CardTitle className="text-sm font-semibold">{col.label}</CardTitle>
            <Badge variant="secondary" className="text-xs">
              {col.page.total}
            </Badge>
          </div>
          <ScrollArea className="flex-1 p-3">
            {col.page.items.map((task) => (
              <TaskCard key={task.id} task={task} />
            ))}
            {col.page.items.length === 0 && (
              <p className="py-8 text-center text-xs text-muted-foreground">
                No tasks
              </p>
            )}
            {col.page.total > col.page.items.length && (
              <div className="pt-2 text-center text-xs text-muted-foreground">
                Showing {col.page.items.length} of {col.page.total}
              </div>
            )}
          </ScrollArea>
        </div>
      ))}
    </div>
  );
}
