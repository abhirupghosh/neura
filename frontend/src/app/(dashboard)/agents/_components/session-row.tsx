"use client";

import { createContext, useContext, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { StatusBadge } from "@/components/ui/status-badge";
import type { StatusTone } from "@/components/ui/status-tone";
import { TableCell, TableRow } from "@/components/ui/table";
import {
  AGENT_REACH_LABEL,
  AGENT_REACH_TITLE,
  AGENT_STATE_LABEL,
  AGENT_SURFACE_LABEL,
  AGENT_TOOL_LABEL,
  type AgentState,
  type SessionView,
} from "@/lib/api/agent-mesh";
import { formatRelative } from "@/lib/format-relative";

const SelectSessionContext = createContext<(session: SessionView) => void>(() => {});

export function SelectSessionProvider({ onSelect, children }: { onSelect: (session: SessionView) => void; children: ReactNode }) {
  return <SelectSessionContext.Provider value={onSelect}>{children}</SelectSessionContext.Provider>;
}

const TICKET_ID = /^([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)#([0-9]+)$/;
const STATE_TONE: Record<AgentState, StatusTone> = {
  busy: "info",
  idle: "success",
  waiting: "warning",
  unknown: "neutral",
  gone: "neutral",
};

function text(value: string | null): string {
  return value || "\u2014";
}

export function SessionRow({ session, stale = false }: { session: SessionView; stale?: boolean }) {
  const select = useContext(SelectSessionContext);
  const ticket = session.ticket_id;
  const match = ticket ? TICKET_ID.exec(ticket) : null;
  const href = match ? `https://github.com/${match[1]}/${match[2]}/issues/${match[3]}` : null;
  const activity = session.last_activity_at ? new Date(session.last_activity_at) : null;
  const effectiveState = stale ? "unknown" : session.state;
  const open = () => select(session);
  return (
    <TableRow
      data-testid="session-row"
      tabIndex={0}
      className="cursor-pointer"
      onClick={open}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          open();
        }
      }}
    >
      <TableCell>
        <div className="flex items-center gap-1.5">
          <span>{AGENT_TOOL_LABEL[session.tool] ?? session.tool}</span>
          <Badge variant="outline" data-testid="session-surface">
            {AGENT_SURFACE_LABEL[session.surface] ?? session.surface}
          </Badge>
        </div>
      </TableCell>
      <TableCell>
        {text(session.name)}
        {session.pending_messages > 0 ? (
          <Badge variant="secondary" className="ml-2" data-testid="pending-messages">
            {session.pending_messages}
          </Badge>
        ) : null}
      </TableCell>
      <TableCell>
        <StatusBadge tone={STATE_TONE[effectiveState]} dot={effectiveState === "busy" || effectiveState === "waiting"}>
          {AGENT_STATE_LABEL[effectiveState]}
        </StatusBadge>
      </TableCell>
      <TableCell>
        <span title={AGENT_REACH_TITLE[session.reach]}>{AGENT_REACH_LABEL[session.reach]}</span>
      </TableCell>
      <TableCell>{text(session.repo)}</TableCell>
      <TableCell>{text(session.branch)}</TableCell>
      <TableCell>
        {ticket && href ? (
          <a href={href} target="_blank" rel="noreferrer" className="underline-offset-4 hover:underline" onClick={(event) => event.stopPropagation()}>
            {ticket}
          </a>
        ) : (
          text(ticket)
        )}
      </TableCell>
      <TableCell>
        {activity && !Number.isNaN(activity.getTime()) ? formatRelative(activity) : "\u2014"}
      </TableCell>
    </TableRow>
  );
}
