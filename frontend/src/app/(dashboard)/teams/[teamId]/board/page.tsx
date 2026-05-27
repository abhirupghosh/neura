"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { TeamKanbanBoard } from "@/components/linear/team-kanban-board";
import { AgentOrchestratorDetailDrawer } from "@/components/linear/agent-orchestrator-detail-drawer";
import { writeLastTeamId } from "@/lib/api/agent-orchestrator";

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
        onClose={() => setSelectedIssueId(null)}
      />
    </div>
  );
}
