import type { HostView } from "@/lib/api/agent-mesh";
import { formatRelative } from "@/lib/format-relative";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { StatusBadge } from "@/components/ui/status-badge";
import { Table, TableBody, TableHead, TableHeader, TableRow } from "@/components/ui/table";

import { SessionRow } from "./session-row";

const COLUMNS = ["Tool", "Name", "State", "Reach", "Repo", "Branch", "Ticket", "Last activity"];

export function HostCard({ host }: { host: HostView }) {
  const stale = host.daemon_status === "stale";
  const owner = host.owner.name || host.owner.email || host.owner.user_id;
  const seen = new Date(host.last_seen_at);
  return (
    <Card data-testid="host-card" className="gap-0 py-0">
      <CardHeader className="border-b px-4 py-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <CardTitle>{host.hostname}</CardTitle>
            <CardDescription>
              {owner}
              {host.os ? ` · ${host.os}` : ""}
              {` · ${host.sessions.length} ${host.sessions.length === 1 ? "agent" : "agents"}`}
            </CardDescription>
          </div>
          <StatusBadge tone={stale ? "warning" : "success"} dot data-testid="daemon-status">
            {host.daemon_status}
          </StatusBadge>
        </div>
        {stale ? (
          <p className="text-body-sm text-muted-foreground">
            daemon not reporting since {Number.isNaN(seen.getTime()) ? host.last_seen_at : formatRelative(seen)}
          </p>
        ) : null}
      </CardHeader>
      <CardContent className="px-0">
        <Table aria-label={`Sessions on ${host.hostname}`}>
          <TableHeader>
            <TableRow>
              {COLUMNS.map((column) => (
                <TableHead key={column}>{column}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {host.sessions.map((session) => (
              <SessionRow key={session.session_id} session={session} stale={stale} />
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}
