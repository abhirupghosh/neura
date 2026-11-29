"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Bot } from "lucide-react";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { DataLoadError } from "@/components/ui/data-load-error";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select, type SelectOption } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  AGENT_STATE_LABEL,
  AGENT_TOOLS,
  AgentMeshApiError,
  setDnd,
  useAgentDnd,
  useAgentSessions,
  type AgentSessionFilters,
  type AgentState,
  type AgentTool,
  type HostOwner,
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
  ...AGENT_TOOLS.map((tool) => ({ value: tool, label: tool })),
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

export default function AgentsPage() {
  const [ownerDraft, setOwnerDraft] = useState("");
  const [filters, setFilters] = useState<AgentSessionFilters>({});
  useEffect(() => {
    const trimmed = ownerDraft.trim() || undefined;
    if (trimmed === filters.user_id) return;
    const timer = setTimeout(() => {
      setFilters((current) => ({ ...current, user_id: trimmed }));
    }, 250);
    return () => clearTimeout(timer);
  }, [ownerDraft, filters.user_id]);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [fallbackSelected, setFallbackSelected] = useState<{
    session: SessionView;
    owner: HostOwner | null;
    stale: boolean;
  } | null>(null);

  const { data, error, isLoading, mutate } = useAgentSessions(filters);
  const hosts = useMemo(() => data?.hosts ?? [], [data?.hosts]);
  const disabled = error instanceof AgentMeshApiError && error.status === 404;
  const hasFilters = Boolean(
    filters.user_id || filters.tool || filters.state || filters.include_gone,
  );

  const openSession = useCallback(
    (session: SessionView) => {
      const host = hosts.find((item) =>
        item.sessions.some((row) => row.session_id === session.session_id),
      );
      setSelectedId(session.session_id);
      setFallbackSelected({
        session,
        owner: host?.owner ?? null,
        stale: host?.daemon_status === "stale",
      });
    },
    [hosts],
  );

  const liveSelected = useMemo(() => {
    if (!selectedId) return null;
    for (const host of hosts) {
      const found = host.sessions.find((row) => row.session_id === selectedId);
      if (found) {
        const stale = host.daemon_status === "stale";
        return {
          session: stale ? { ...found, state: "unknown" as const } : found,
          owner: host.owner,
        };
      }
    }
    if (fallbackSelected && fallbackSelected.session.session_id === selectedId) {
      return {
        session: fallbackSelected.stale
          ? { ...fallbackSelected.session, state: "unknown" as const }
          : fallbackSelected.session,
        owner: fallbackSelected.owner,
      };
    }
    return null;
  }, [selectedId, hosts, fallbackSelected]);

  const knownOwners = useMemo(() => {
    const map = new Map<string, HostOwner>();
    for (const host of hosts) {
      map.set(host.owner.user_id, host.owner);
    }
    return map;
  }, [hosts]);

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
        description="Live coding-agent sessions, grouped by host."
        actions={!disabled ? <DndControl enabled={!disabled} /> : undefined}
      />
      {!disabled ? (
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex w-52 flex-col gap-1 text-body-sm text-muted-foreground">
            Owner
            <Input
              size="sm"
              aria-label="Owner"
              placeholder="User id"
              value={ownerDraft}
              onChange={(event) => setOwnerDraft(event.target.value)}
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
