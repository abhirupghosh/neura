"use client";

import { useState } from "react";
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
  const [filters, setFilters] = useState<AgentSessionFilters>({});
  const { data, error, isLoading, mutate } = useAgentSessions(filters);
  const hosts = data?.hosts ?? [];

  let body;
  if (error?.status === 404) {
    body = <EmptyState title="Agent Mesh is not enabled." />;
  } else if (error) {
    body = (
      <DataLoadError
        what="agent sessions"
        detail={`HTTP ${error.status}`}
        onRetry={() => void mutate()}
      />
    );
  } else if (isLoading || !data) {
    body = <Skeleton className="h-40" />;
  } else if (hosts.length === 0) {
    body = (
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
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex w-52 flex-col gap-1 text-body-sm text-muted-foreground">
          Owner
          <Input
            size="sm"
            aria-label="Owner"
            placeholder="User id"
            value={filters.user_id ?? ""}
            onChange={(event) =>
              setFilters({ ...filters, user_id: event.target.value.trim() || undefined })
            }
          />
        </label>
        {(
          [
            ["Tool", "tool", TOOL_OPTIONS],
            ["State", "state", STATE_OPTIONS],
          ] as const
        ).map(([label, key, options]) => (
          <label key={key} className="flex w-44 flex-col gap-1 text-body-sm text-muted-foreground">
            {label}
            <Select
              size="sm"
              aria-label={label}
              value={filters[key] ?? "all"}
              options={options}
              onValueChange={(value) =>
                setFilters({
                  ...filters,
                  [key]: chosen<AgentTool | AgentState>(value),
                })
              }
            />
          </label>
        ))}
        <div className="flex h-8 items-center gap-2 text-body-sm">
          <Switch
            size="sm"
            checked={filters.include_gone === true}
            aria-label="Show ended"
            onCheckedChange={(checked) => setFilters({ ...filters, include_gone: checked })}
          />
          <span>Show ended</span>
        </div>
      </div>
      {body}
    </div>
  );
}
