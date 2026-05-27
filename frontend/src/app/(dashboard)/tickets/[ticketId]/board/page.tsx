"use client";

import { useParams } from "next/navigation";
import { TicketKanbanBoard } from "@/components/linear/ticket-kanban-board";
import { AgentOrchestratorDetailDrawer } from "@/components/linear/agent-orchestrator-detail-drawer";
import { useCallback, useState } from "react";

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

  return (
    <div className="space-y-4">
      <TicketKanbanBoard
        ticketId={ticketId}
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
