"use client";

import { useParams } from "next/navigation";
import { TicketKanbanBoard } from "@/components/linear/ticket-kanban-board";
import { AgentOrchestratorDetailDrawer } from "@/components/linear/agent-orchestrator-detail-drawer";
import { useCallback, useMemo, useState } from "react";
import { useTicketAgentBoard } from "@/lib/api/agent-orchestrator";

/**
 * Ticket-scoped kanban — renders one Linear ticket (treated as an
 * "epic") plus every Linear sub-issue, each annotated with the
 * agent-orchestrator overlay. Lives at
 * ``/tickets/[ticketId]/board``.
 *
 * The page owns the ``selectedIssueId`` used by the timeline drawer
 * because two callsites can trigger it — the board's "View timeline"
 * button (epic-scoped) and any card click (sub-issue-scoped). Lifting
 * the state here keeps both in sync.
 */
export default function TicketBoardPage() {
  const params = useParams();
  const ticketId = params.ticketId as string;
  const [selectedIssueId, setSelectedIssueId] = useState<string | null>(null);
  const handleSelect = useCallback((issueId: string | null) => {
    setSelectedIssueId(issueId);
  }, []);

  // SWR de-dupes — same in-flight fetch as TicketKanbanBoard. We only
  // read the URL + identifier of the selected issue for the drawer
  // header's "View in Linear" link.
  const { data: boardData } = useTicketAgentBoard(ticketId);
  const selectedIssue = useMemo(() => {
    if (!selectedIssueId || !boardData) return null;
    if (boardData.parent.issue.id === selectedIssueId) return boardData.parent.issue;
    return (
      boardData.sub_issues.find((s) => s.issue.id === selectedIssueId)?.issue ?? null
    );
  }, [boardData, selectedIssueId]);

  return (
    <div className="space-y-4">
      <TicketKanbanBoard
        ticketId={ticketId}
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
