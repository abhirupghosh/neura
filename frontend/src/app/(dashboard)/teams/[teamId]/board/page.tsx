"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { TeamKanbanBoard } from "@/components/linear/team-kanban-board";
import { AgentOrchestratorDetailDrawer } from "@/components/linear/agent-orchestrator-detail-drawer";
import {
  useTeamBoard,
  writeLastTeamId,
} from "@/lib/api/agent-orchestrator";

/**
 * Team-scoped kanban — root issues for one Linear team. Sub-issues
 * are deliberately hidden here; parents render a "N sub-issues →"
 * chip and clicking drills into ``/tickets/[identifier]/board``
 * (handled inside :class:`TeamKanbanBoard`).
 *
 * The page owns ``selectedIssueId`` for the timeline drawer just like
 * the ticket-board page — leaf cards open it in place. Drill-in cards
 * never reach the drawer state.
 *
 * Side-effect: persists the current team to localStorage on mount so
 * ``/board`` resolves here next time without an extra round-trip.
 */
export default function TeamBoardPage() {
  const params = useParams();
  const teamId = params.teamId as string;
  const [selectedIssueId, setSelectedIssueId] = useState<string | null>(null);
  const handleSelect = useCallback((issueId: string | null) => {
    setSelectedIssueId(issueId);
  }, []);

  // SWR de-dupes by key, so this is the same in-flight request as the
  // one inside TeamKanbanBoard — used here only to resolve the Linear
  // URL + human identifier for the drawer header.
  const { data: boardData } = useTeamBoard(teamId);
  const selectedIssue = useMemo(() => {
    if (!selectedIssueId) return null;
    return boardData?.issues.find((r) => r.issue.id === selectedIssueId)?.issue ?? null;
  }, [boardData, selectedIssueId]);

  useEffect(() => {
    if (teamId) writeLastTeamId(teamId);
  }, [teamId]);

  return (
    <div className="space-y-4">
      <TeamKanbanBoard
        teamId={teamId}
        selectedIssueId={selectedIssueId}
        onSelectIssue={handleSelect}
      />
      <AgentOrchestratorDetailDrawer
        linearIssueId={selectedIssueId}
        linearUrl={selectedIssue?.url ?? null}
        linearIdentifier={selectedIssue?.identifier ?? null}
        onClose={() => setSelectedIssueId(null)}
      />
    </div>
  );
}
