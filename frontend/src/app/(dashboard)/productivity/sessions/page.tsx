"use client";

import { Suspense, useState } from "react";
import Link from "next/link";

import { Skeleton } from "@/components/ui/skeleton";
import { SESSION_CLASSES, type SessionItem } from "@/lib/api/productivity";
import { humanize } from "@/lib/productivity-metrics";

import { DrilldownTable, type DrilldownColumn } from "../_components/drilldown-table";
import { formatNumber, formatTimestamp } from "../_components/format";
import { Picker } from "../_components/picker";
import { InsightPanel } from "../_components/insights/insight-panel";
import { insightProps } from "../_components/insights/insight-props";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";

export default function ProductivitySessionsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell show={{ repo: true, tool: true }}>
        {(ctx) => <Sessions ctx={ctx} />}
      </ProductivityShell>
    </Suspense>
  );
}

const CLASS_OPTIONS = ["", ...SESSION_CLASSES] as const;

function Sessions({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, canViewOthers } = ctx;
  const [sessionClass, setSessionClass] = useState<string>("");

  const columns: DrilldownColumn<SessionItem>[] = [
    {
      key: "started",
      header: "Started",
      className: "whitespace-nowrap",
      cell: (r) => formatTimestamp(r.started_at),
    },
    ...(canViewOthers
      ? [{ key: "user", header: "Person", cell: (r: SessionItem) => labelFor(r.user_id) }]
      : []),
    { key: "class", header: "Class", cell: (r) => humanize(r.session_class) },
    { key: "repo", header: "Repo", className: "max-w-40 truncate", cell: (r) => r.repo ?? "—" },
    { key: "tool", header: "Tool", cell: (r) => r.tool ?? "—" },
    { key: "prompts", header: "Prompts", align: "right", cell: (r) => formatNumber(r.human_prompts) },
    { key: "agent", header: "Agent min", align: "right", cell: (r) => formatNumber(r.agent_minutes) },
    {
      key: "session",
      header: "Session",
      cell: (r) => (
        <Link
          href={`/transcripts/${encodeURIComponent(r.session_id)}`}
          className="text-interactive underline-offset-2 hover:underline"
        >
          {r.session_id.slice(0, 8)}
        </Link>
      ),
    },
  ];

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <InsightPanel panel="sessions" {...insightProps(ctx)} />
      <DrilldownTable
        title="Sessions"
        kind="sessions"
        scope={filters.people}
        window={win}
        filters={{ session_class: sessionClass || undefined, repo: filters.repo, tool: filters.tool }}
        columns={columns}
        rowKey={(r) => r.session_id}
        enabled={ready}
        actions={
          <Picker
            label="Class"
            value={sessionClass}
            options={CLASS_OPTIONS}
            optionLabel={(c) => (c ? humanize(c) : "Any")}
            onChange={setSessionClass}
          />
        }
        emptyTitle="No sessions match"
      />
    </div>
  );
}
