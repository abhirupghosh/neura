"use client";

import { useEffect, useState, useCallback } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getLinearBoard, moveLinearIssue, syncLinearProject } from "@/lib/api";
import type { LinearBoardColumn, LinearBoardResponse, LinearIssue } from "@/lib/types";
import { KanbanColumn } from "./kanban-column";
import { IssueDetailPanel } from "./issue-detail-panel";
import { CreateIssueDialog } from "./create-issue-dialog";

interface KanbanBoardProps {
  projectId: string;
}

export function KanbanBoard({ projectId }: KanbanBoardProps) {
  const [board, setBoard] = useState<LinearBoardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedIssue, setSelectedIssue] = useState<LinearIssue | null>(null);

  const fetchBoard = useCallback(async () => {
    try {
      setError(null);
      const data = await getLinearBoard(projectId);
      setBoard(data);
      if (data.syncing) {
        setSyncing(true);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load board");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    fetchBoard();
  }, [fetchBoard]);

  // Auto-poll when a sync is in progress
  useEffect(() => {
    if (!syncing) return;
    const interval = setInterval(async () => {
      try {
        const data = await getLinearBoard(projectId);
        setBoard(data);
        if (!data.syncing) {
          setSyncing(false);
        }
      } catch {
        // keep polling — sync may still be running
      }
    }, 5000);
    return () => clearInterval(interval);
  }, [syncing, projectId]);

  const handleDrop = async (issueId: string, stateId: string) => {
    if (!board) return;

    // Optimistic update
    setBoard((prev) => {
      if (!prev) return prev;
      const newColumns = prev.columns.map((col) => ({
        ...col,
        issues: col.issues.filter((i) => i.id !== issueId),
      }));
      const issue = prev.columns
        .flatMap((c) => c.issues)
        .find((i) => i.id === issueId);
      if (issue) {
        const targetCol = newColumns.find((c) => c.state.id === stateId);
        if (targetCol) {
          targetCol.issues.push({ ...issue, state_id: stateId });
        }
      }
      return { ...prev, columns: newColumns };
    });

    try {
      await moveLinearIssue(issueId, { state_id: stateId });
    } catch {
      // Revert on error
      void fetchBoard();
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      await syncLinearProject(projectId);
      // fetchBoard updates syncing based on the server's `syncing` flag,
      // so we do NOT reset syncing here — the auto-poll will clear it.
      await fetchBoard();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync failed");
      setSyncing(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-red-600">Error loading board</h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={fetchBoard} className="mt-4" size="sm">
          Retry
        </Button>
      </div>
    );
  }

  if (!board || board.columns.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium">No board data</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Connect a Linear team in project settings and sync to see the board.
        </p>
        <Button onClick={handleSync} className="mt-4" size="sm" disabled={syncing}>
          <RefreshCw className={`mr-2 h-4 w-4 ${syncing ? "animate-spin" : ""}`} />
          {syncing ? "Syncing..." : "Sync Now"}
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Board</h2>
        <div className="flex items-center gap-2">
          <CreateIssueDialog projectId={projectId} onCreated={() => fetchBoard()} />
          <Button
            variant="outline"
            size="sm"
            onClick={handleSync}
            disabled={syncing}
          >
            <RefreshCw className={`mr-2 h-4 w-4 ${syncing ? "animate-spin" : ""}`} />
            {syncing ? "Syncing..." : "Sync"}
          </Button>
        </div>
      </div>

      <div className="flex gap-4 overflow-x-auto pb-4">
        {board.columns.map((col: LinearBoardColumn) => (
          <KanbanColumn
            key={col.state.id}
            state={col.state}
            issues={col.issues}
            onIssueClick={setSelectedIssue}
            onDrop={handleDrop}
          />
        ))}
      </div>

      {selectedIssue && (
        <IssueDetailPanel
          issue={selectedIssue}
          projectId={projectId}
          onClose={() => setSelectedIssue(null)}
          onUpdate={() => fetchBoard()}
        />
      )}
    </div>
  );
}
