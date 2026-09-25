"use client";

import { Suspense, useState, type FormEvent } from "react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import type { PromptItem } from "@/lib/api/productivity";

import { DrilldownTable, type DrilldownColumn } from "../_components/drilldown-table";
import { formatDuration, formatNumber, formatTimestamp, truncate } from "../_components/format";
import { InsightPanel } from "../_components/insights/insight-panel";
import { insightProps } from "../_components/insights/insight-props";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";

export default function ProductivityPromptsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell show={{ repo: true, tool: true }}>
        {(ctx) => <Prompts ctx={ctx} />}
      </ProductivityShell>
    </Suspense>
  );
}

function Prompts({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, canViewOthers } = ctx;
  const [draftQ, setDraftQ] = useState("");
  const [draftMin, setDraftMin] = useState("");
  const [applied, setApplied] = useState<{ q?: string; min_chars?: number }>({});

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const min = Number(draftMin);
    setApplied({
      q: draftQ.trim() || undefined,
      min_chars: draftMin && Number.isFinite(min) && min > 0 ? Math.floor(min) : undefined,
    });
  };

  const columns: DrilldownColumn<PromptItem>[] = [
    { key: "ts", header: "When", className: "whitespace-nowrap", cell: (r) => formatTimestamp(r.ts) },
    ...(canViewOthers
      ? [{ key: "user", header: "Person", cell: (r: PromptItem) => labelFor(r.user_id) }]
      : []),
    {
      key: "preview",
      header: "Prompt",
      primary: true,
      className: "min-w-64 max-w-lg",
      cell: (r) => <span className="line-clamp-2">{truncate(r.preview, 220)}</span>,
    },
    { key: "repo", header: "Repo", className: "max-w-40 truncate", cell: (r) => r.repo ?? "—" },
    { key: "tool", header: "Tool", cell: (r) => r.tool ?? "—" },
    { key: "chars", header: "Chars", align: "right", cell: (r) => formatNumber(r.chars) },
    { key: "run", header: "Agent run", align: "right", cell: (r) => formatDuration(r.agent_run_sec) },
    { key: "wait", header: "Wait", align: "right", cell: (r) => formatDuration(r.human_wait_sec) },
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
      <InsightPanel panel="clarity" {...insightProps(ctx)} />
      <DrilldownTable
        title="Prompts"
        description="Human prompts only; previews have system reminders stripped."
        kind="prompts"
        scope={filters.people}
        window={win}
        filters={{ repo: filters.repo, tool: filters.tool, ...applied }}
        columns={columns}
        rowKey={(r) => r.id}
        enabled={ready}
        actions={
          <form onSubmit={onSubmit} className="flex flex-wrap items-center gap-2" role="search">
            <Input
              aria-label="Search prompts"
              placeholder="Search text"
              className="h-9 w-44"
              value={draftQ}
              onChange={(e) => setDraftQ(e.target.value)}
            />
            <Input
              aria-label="Minimum characters"
              placeholder="Min chars"
              inputMode="numeric"
              className="h-9 w-28"
              value={draftMin}
              onChange={(e) => setDraftMin(e.target.value.replace(/\D/g, ""))}
            />
            <Button type="submit" size="sm" variant="outline">
              Apply
            </Button>
          </form>
        }
        emptyTitle="No prompts match"
      />
    </div>
  );
}
