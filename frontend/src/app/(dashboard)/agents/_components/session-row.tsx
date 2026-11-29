import {
  AGENT_REACH_LABEL,
  AGENT_REACH_TITLE,
  AGENT_STATE_LABEL,
  type SessionView,
} from "@/lib/api/agent-mesh";
import { formatRelative } from "@/lib/format-relative";
import { TableCell, TableRow } from "@/components/ui/table";

const TICKET_ID = /^([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)#([0-9]+)$/;

function text(value: string | null): string {
  return value || "\u2014";
}

export function SessionRow({ session, stale = false }: { session: SessionView; stale?: boolean }) {
  const ticket = session.ticket_id;
  const match = ticket ? TICKET_ID.exec(ticket) : null;
  const href = match ? `https://github.com/${match[1]}/${match[2]}/issues/${match[3]}` : null;
  const activity = session.last_activity_at ? new Date(session.last_activity_at) : null;
  const effectiveState = stale ? "unknown" : session.state;
  return (
    <TableRow data-testid="session-row">
      <TableCell>{session.tool}</TableCell>
      <TableCell>{text(session.name)}</TableCell>
      <TableCell>{AGENT_STATE_LABEL[effectiveState]}</TableCell>
      <TableCell>
        <span title={AGENT_REACH_TITLE[session.reach]}>{AGENT_REACH_LABEL[session.reach]}</span>
      </TableCell>
      <TableCell>{text(session.repo)}</TableCell>
      <TableCell>{text(session.branch)}</TableCell>
      <TableCell>
        {ticket && href ? (
          <a href={href} target="_blank" rel="noreferrer" className="underline-offset-4 hover:underline">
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
