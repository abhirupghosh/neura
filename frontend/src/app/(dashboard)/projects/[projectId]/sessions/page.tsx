"use client";

import { useParams } from "next/navigation";
import useSWR from "swr";
import { Terminal } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { listProjectSessions } from "@/lib/api";
import type { CLISessionResponse } from "@/lib/types";

const STATUS_COLORS: Record<string, string> = {
  initializing: "bg-gray-500/10 text-gray-500",
  running: "bg-blue-500/10 text-blue-500",
  waiting: "bg-yellow-500/10 text-yellow-500",
  completed: "bg-green-500/10 text-green-500",
  error: "bg-red-500/10 text-red-500",
  stopped: "bg-gray-500/10 text-gray-500",
};

export default function ProjectSessionsPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  const { data: sessions, isLoading } = useSWR<CLISessionResponse[]>(
    `project-sessions-${projectId}`,
    () => listProjectSessions(projectId)
  );

  if (isLoading) {
    return (
      <div className="space-y-3">
        {[1, 2, 3].map((i) => (
          <div
            key={i}
            className="h-16 animate-pulse rounded-lg border bg-muted"
          />
        ))}
      </div>
    );
  }

  if (!sessions || sessions.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
        <Terminal className="mb-4 h-12 w-12 text-muted-foreground" />
        <h3 className="text-lg font-medium">No sessions yet</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Agents have not run any sessions in this project yet. Sessions will
          appear here as agents work.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-[1fr_120px_120px_140px] gap-4 border-b px-4 py-2 text-xs font-medium text-muted-foreground">
        <span>Name</span>
        <span>Tool</span>
        <span>Status</span>
        <span>Created</span>
      </div>
      {sessions.map((s) => (
        <div
          key={s.session_id}
          className="grid grid-cols-[1fr_120px_120px_140px] gap-4 items-center rounded-md border px-4 py-3 text-sm transition-colors hover:bg-accent/50"
        >
          <div className="min-w-0">
            <p className="truncate font-medium">{s.name || s.session_id}</p>
            <p className="truncate text-xs text-muted-foreground">
              {s.branch}
            </p>
          </div>
          <div>
            <Badge variant="outline" className="text-xs">
              {s.tool}
            </Badge>
          </div>
          <div>
            <Badge
              variant="secondary"
              className={STATUS_COLORS[s.status] || ""}
            >
              {s.status}
            </Badge>
          </div>
          <div className="text-xs text-muted-foreground">
            {new Date(s.created_at * 1000).toLocaleDateString()}
          </div>
        </div>
      ))}
    </div>
  );
}
