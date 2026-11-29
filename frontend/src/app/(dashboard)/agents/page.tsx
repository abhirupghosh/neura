"use client";

import { useState } from "react";
import { Bot } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { DataLoadError } from "@/components/ui/data-load-error";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select, type SelectOption } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusBadge } from "@/components/ui/status-badge";
import { Switch } from "@/components/ui/switch";
import {
  AGENT_STATE_LABEL,
  AGENT_TOOL_LABEL,
  AGENT_TOOLS,
  AgentMeshApiError,
  setDnd,
  useAgentDnd,
  useAgentSessions,
  type AgentSessionFilters,
  type AgentState,
  type AgentTool,
  type HostOwner,
  type HostView,
  type SessionView,
} from "@/lib/api/agent-mesh";

import { HostCard } from "./_components/host-card";
import { SelectSessionProvider } from "./_components/session-row";
import { SessionDrawer } from "./_components/session-drawer";

type DndOptionKey = "off" | "1h" | "4h" | "tomorrow";

const DND_OPTIONS: readonly { key: DndOptionKey; label: string }[] = [
  { key: "off", label: "Off" },
  { key: "1h", label: "1 hour" },
  { key: "4h", label: "4 hours" },
  { key: "tomorrow", label: "Until tomorrow" },
];

function minutesForDndOption(key: DndOptionKey): number {
  if (key === "off") return 0;
  if (key === "1h") return 60;
  if (key === "4h") return 240;
  const now = new Date();
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 0, 0, 0, 0);
  const diffMinutes = Math.ceil((tomorrow.getTime() - now.getTime()) / 60_000);
  return Math.min(1440, Math.max(1, diffMinutes));
}

function DndControl({ enabled }: { enabled: boolean }) {
  const { data, mutate } = useAgentDnd(enabled);
  const [selectedKey, setSelectedKey] = useState<DndOptionKey | null>(null);
  const [saving, setSaving] = useState(false);
  const [dndError, setDndError] = useState<string | null>(null);

  const serverUntil = data?.dnd_until ? new Date(data.dnd_until) : null;
  const serverActive = serverUntil !== null && !Number.isNaN(serverUntil.getTime()) && serverUntil.getTime() > Date.now();
  const activeKey: DndOptionKey | null = selectedKey ?? (data === undefined ? null : serverActive ? null : "off");

  async function onPick(key: DndOptionKey) {
    if (saving) return;
    setSaving(true);
    setDndError(null);
    const previousKey = selectedKey;
    setSelectedKey(key);
    try {
      const updated = await setDnd(minutesForDndOption(key));
      await mutate(updated, { revalidate: false });
      if (!updated.dnd_until) setSelectedKey("off");
    } catch (err) {
      setSelectedKey(previousKey);
      setDndError(err instanceof AgentMeshApiError ? err.message : "Failed to update do not disturb");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-col items-end gap-1">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Do not disturb">
        <span className="text-body-sm text-muted-foreground">
          {serverActive && serverUntil
            ? `Do not disturb until ${serverUntil.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
            : "Do not disturb"}
        </span>
        {DND_OPTIONS.map(({ key, label }) => (
          <Button
            key={key}
            type="button"
            size="sm"
            disabled={saving}
            variant={activeKey === key ? "secondary" : "outline"}
            aria-pressed={activeKey === key}
            onClick={() => void onPick(key)}
          >
            {label}
          </Button>
        ))}
      </div>
      {dndError ? (
        <p role="alert" className="text-caption text-destructive">
          {dndError}
        </p>
      ) : null}
    </div>
  );
}

const TOOL_OPTIONS: SelectOption[] = [
  { value: "all", label: "All tools" },
  ...AGENT_TOOLS.map((tool) => ({ value: tool, label: AGENT_TOOL_LABEL[tool] })),
];
const STATE_OPTIONS: SelectOption[] = [
  { value: "all", label: "All states" },
  ...(Object.keys(AGENT_STATE_LABEL) as AgentState[]).map((state) => ({
    value: state,
    label: AGENT_STATE_LABEL[state],
  })),
];

function chosen<T extends string>(value: string | null): T | undefined {
  return value && value !== "all" ? (value as T) : undefined;
}

function filterHosts(hosts: HostView[], ownerQuery: string, searchQuery: string): HostView[] {
  const ownerNeedle = ownerQuery.trim().toLowerCase();
  const searchNeedle = searchQuery.trim().toLowerCase();
  if (!ownerNeedle && !searchNeedle) return hosts;
  const filtered: HostView[] = [];
  for (const host of hosts) {
    if (ownerNeedle) {
      const ownerHay = `${host.owner.name} ${host.owner.email} ${host.owner.user_id}`.toLowerCase();
      if (!ownerHay.includes(ownerNeedle)) continue;
    }
    if (!searchNeedle) {
      filtered.push(host);
      continue;
    }
    const hostMatch = host.hostname.toLowerCase().includes(searchNeedle);
    const matchingSessions = hostMatch
      ? host.sessions
      : host.sessions.filter((row) =>
          `${row.name ?? ""} ${row.repo ?? ""} ${row.branch ?? ""} ${row.ticket_id ?? ""}`
            .toLowerCase()
            .includes(searchNeedle),
        );
    if (matchingSessions.length > 0) {
      filtered.push({ ...host, sessions: matchingSessions });
    }
  }
  return filtered;
}

export default function AgentsPage() {
  const [ownerDraft, setOwnerDraft] = useState("");
  const [searchDraft, setSearchDraft] = useState("");
  const [filters, setFilters] = useState<AgentSessionFilters>({});

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [fallbackSelected, setFallbackSelected] = useState<{
    session: SessionView;
    owner: HostOwner | null;
    stale: boolean;
  } | null>(null);

  const { data, error, isLoading, mutate } = useAgentSessions(filters);
  const allHosts = data?.hosts ?? [];
  const hosts = filterHosts(allHosts, ownerDraft, searchDraft);
  const disabled = error instanceof AgentMeshApiError && error.status === 404;
  const hasFilters = Boolean(
    ownerDraft.trim() || searchDraft.trim() || filters.tool || filters.state || filters.include_gone,
  );

  let totalLive = 0;
  let workingCount = 0;
  let idleCount = 0;
  let waitingCount = 0;
  let onlineHosts = 0;
  for (const host of hosts) {
    if (host.daemon_status === "online") onlineHosts += 1;
    const stale = host.daemon_status === "stale";
    for (const row of host.sessions) {
      const st = stale ? "unknown" : row.state;
      if (st !== "gone") totalLive += 1;
      if (st === "busy") workingCount += 1;
      else if (st === "idle") idleCount += 1;
      else if (st === "waiting") waitingCount += 1;
    }
  }

  function openSession(session: SessionView) {
    const host = allHosts.find((item) =>
      item.sessions.some((row) => row.session_id === session.session_id),
    );
    setSelectedId(session.session_id);
    setFallbackSelected({
      session,
      owner: host?.owner ?? null,
      stale: host?.daemon_status === "stale",
    });
  }

  let liveSelected: { session: SessionView; owner: HostOwner | null } | null = null;
  if (selectedId) {
    for (const host of allHosts) {
      const found = host.sessions.find((row) => row.session_id === selectedId);
      if (found) {
        const stale = host.daemon_status === "stale";
        liveSelected = {
          session: stale ? { ...found, state: "unknown" as const } : found,
          owner: host.owner,
        };
        break;
      }
    }
    if (!liveSelected && fallbackSelected && fallbackSelected.session.session_id === selectedId) {
      liveSelected = {
        session: fallbackSelected.stale
          ? { ...fallbackSelected.session, state: "unknown" as const }
          : fallbackSelected.session,
        owner: fallbackSelected.owner,
      };
    }
  }

  const knownOwners = new Map<string, HostOwner>();
  for (const host of allHosts) {
    knownOwners.set(host.owner.user_id, host.owner);
  }

  let body;
  if (disabled) {
    body = <EmptyState title="Agent Mesh is not enabled." />;
  } else if (error) {
    body = (
      <DataLoadError
        what="agent sessions"
        detail={error instanceof AgentMeshApiError ? `HTTP ${error.status}` : error.message}
        onRetry={() => void mutate()}
      />
    );
  } else if (isLoading || !data) {
    body = <Skeleton className="h-40" />;
  } else if (hosts.length === 0) {
    body = hasFilters ? (
      <EmptyState icon={Bot} title="No agent sessions match the current filters." />
    ) : (
      <EmptyState
        icon={Bot}
        title={
          <>
            No live agent sessions. Sessions appear here when the code-telemetry daemon has{" "}
            <code>mesh.enabled</code> turned on.
          </>
        }
      />
    );
  } else {
    body = (
      <div className="flex flex-col gap-4">
        {hosts.map((host) => (
          <HostCard key={host.host_id} host={host} />
        ))}
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6">
      <PageHeader
        title="Agents"
        description="Live coding-agent sessions across T3 Code and terminals, grouped by host."
        actions={!disabled ? <DndControl enabled={!disabled} /> : undefined}
      />
      {!disabled && data ? (
        <div
          data-testid="agents-summary"
          className="grid grid-cols-2 gap-3 sm:grid-cols-5"
        >
          <Card className="py-3">
            <CardContent className="flex flex-col gap-0.5 px-4">
              <span className="text-caption text-muted-foreground">Live agents</span>
              <span className="text-lg font-semibold tabular-nums">{totalLive}</span>
            </CardContent>
          </Card>
          <Card className="py-3">
            <CardContent className="flex flex-col gap-0.5 px-4">
              <span className="text-caption text-muted-foreground">Working</span>
              <span className="text-lg font-semibold tabular-nums">{workingCount}</span>
            </CardContent>
          </Card>
          <Card className="py-3">
            <CardContent className="flex flex-col gap-0.5 px-4">
              <span className="text-caption text-muted-foreground">Idle</span>
              <span className="text-lg font-semibold tabular-nums">{idleCount}</span>
            </CardContent>
          </Card>
          <Card className="py-3">
            <CardContent className="flex flex-col gap-0.5 px-4">
              <span className="text-caption text-muted-foreground">Waiting</span>
              <span className="text-lg font-semibold tabular-nums">{waitingCount}</span>
            </CardContent>
          </Card>
          <Card className="col-span-2 py-3 sm:col-span-1">
            <CardContent className="flex items-center justify-between gap-2 px-4">
              <div className="flex flex-col gap-0.5">
                <span className="text-caption text-muted-foreground">Hosts online</span>
                <span className="text-lg font-semibold tabular-nums">{onlineHosts}</span>
              </div>
              <StatusBadge tone="success" dot>
                Live
              </StatusBadge>
            </CardContent>
          </Card>
        </div>
      ) : null}
      {!disabled ? (
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex w-52 flex-col gap-1 text-body-sm text-muted-foreground">
            Owner
            <Input
              size="sm"
              aria-label="Owner"
              placeholder="Name or email"
              value={ownerDraft}
              onChange={(event) => setOwnerDraft(event.target.value)}
            />
          </label>
          <label className="flex w-56 flex-col gap-1 text-body-sm text-muted-foreground">
            Search
            <Input
              size="sm"
              aria-label="Search"
              placeholder="Repo, branch, host, or name"
              value={searchDraft}
              onChange={(event) => setSearchDraft(event.target.value)}
            />
          </label>
          <label className="flex w-44 flex-col gap-1 text-body-sm text-muted-foreground">
            Tool
            <Select
              size="sm"
              aria-label="Tool"
              value={filters.tool ?? "all"}
              items={TOOL_OPTIONS}
              options={TOOL_OPTIONS}
              onValueChange={(value) =>
                setFilters((current) => ({ ...current, tool: chosen<AgentTool>(value) }))
              }
            />
          </label>
          <label className="flex w-44 flex-col gap-1 text-body-sm text-muted-foreground">
            State
            <Select
              size="sm"
              aria-label="State"
              value={filters.state ?? "all"}
              items={STATE_OPTIONS}
              options={STATE_OPTIONS}
              onValueChange={(value) => {
                const nextState = chosen<AgentState>(value);
                setFilters((current) => ({
                  ...current,
                  state: nextState,
                  include_gone: nextState === "gone" ? true : current.include_gone,
                }));
              }}
            />
          </label>
          <label className="flex h-8 cursor-pointer items-center gap-2 text-body-sm">
            <Switch
              size="sm"
              checked={filters.include_gone === true}
              aria-label="Show ended"
              onCheckedChange={(checked) =>
                setFilters((current) => ({ ...current, include_gone: checked }))
              }
            />
            <span>Show ended</span>
          </label>
        </div>
      ) : null}
      <SelectSessionProvider onSelect={openSession}>{body}</SelectSessionProvider>
      <SessionDrawer
        session={liveSelected?.session ?? null}
        owner={liveSelected?.owner ?? null}
        knownOwners={knownOwners}
        onMessageSent={() => void mutate()}
        onOpenChange={(open) => {
          if (!open) {
            setSelectedId(null);
            setFallbackSelected(null);
          }
        }}
      />
    </div>
  );
}
