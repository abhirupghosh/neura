"use client";

import { useParams } from "next/navigation";
import { TicketKanbanBoard } from "@/components/linear/ticket-kanban-board";
import { AgentOrchestratorDetailDrawer } from "@/components/linear/agent-orchestrator-detail-drawer";
import { useState } from "react";

/**
 * Ticket-scoped kanban — renders one Linear ticket (treated as an
 * "epic") plus every Linear sub-issue, each annotated with the
 * agent-orchestrator overlay. Lives at
 * ``/tickets/[ticketId]/board``.
 */
export default function TicketBoardPage() {
  const params = useParams();
  const ticketId = params.ticketId as string;
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <button
          type="button"
          onClick={() => setDrawerOpen(true)}
          className="text-xs text-primary underline"
        >
          Open timeline
        </button>
      </div>
      <TicketKanbanBoard ticketId={ticketId} />
      <AgentOrchestratorDetailDrawer
        linearIssueId={drawerOpen ? ticketId : null}
        onClose={() => setDrawerOpen(false)}
      />
    </div>
  );
}
