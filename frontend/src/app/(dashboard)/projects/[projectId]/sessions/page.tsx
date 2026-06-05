"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import useSWR from "swr";
import { Terminal } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  listProjectSessions,
  type ProjectPageResponse,
  type ProjectSessionSummary,
} from "@/lib/api";

const STATUS_COLORS: Record<string, string> = {
  initializing: "bg-muted text-muted-foreground",
  running: "bg-surface-info text-surface-info-foreground",
  waiting: "bg-surface-warning text-surface-warning-foreground",
  completed: "bg-surface-success text-surface-success-foreground",
  error: "bg-surface-error text-surface-error-foreground",
  stopped: "bg-muted text-muted-foreground",
};
const SESSIONS_PER_PAGE = 25;

export default function ProjectSessionsPage() {
  const params = useParams();
  const projectId = params.projectId as string;
  const [page, setPage] = useState(1);
  const cursor = page > 1 ? String((page - 1) * SESSIONS_PER_PAGE) : undefined;

  const { data, isLoading } = useSWR<ProjectPageResponse<ProjectSessionSummary>>(
    ["project-sessions", projectId, cursor ?? "first", SESSIONS_PER_PAGE],
    () =>
      listProjectSessions(projectId, {
        per_page: SESSIONS_PER_PAGE,
        cursor,
        view: "summary",
      })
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

  const sessions = data?.items ?? [];
  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.per_page)) : 1;

  if (!data || data.total === 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
        <Terminal className="mb-4 size-12 text-muted-foreground" />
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
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Showing {sessions.length} of {data.total} sessions
        </p>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={page <= 1}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >
            Previous
          </Button>
          <span className="min-w-16 text-center text-xs text-muted-foreground">
            {page} / {totalPages}
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={page >= totalPages}
            onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
          >
            Next
          </Button>
        </div>
      </div>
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
