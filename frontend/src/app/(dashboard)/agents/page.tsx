"use client";

import { useEffect, useState } from "react";
import { Bot } from "lucide-react";

import { PageHeader } from "@/components/page-header";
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
  useAgentSessions,
  type AgentSessionFilters,
  type AgentState,
  type AgentTool,
} from "@/lib/api/agent-mesh";

import { HostCard } from "./_components/host-card";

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

  const { data, error, isLoading, mutate } = useAgentSessions(filters);
  const hosts = data?.hosts ?? [];
  const disabled = error instanceof AgentMeshApiError && error.status === 404;
  const hasFilters = Boolean(
    filters.user_id || filters.tool || filters.state || filters.include_gone,
  );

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
      <PageHeader title="Agents" description="Live coding-agent sessions, grouped by host." />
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
      {body}
    </div>
  );
}
