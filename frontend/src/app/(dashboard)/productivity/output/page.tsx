"use client";

import { Suspense, useMemo, useState } from "react";

import { LineChart } from "@/components/charts/line";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useProductivityMetrics,
  useProductivitySummary,
  useProductivityTimeseries,
  type PrItem,
  type PrState,
} from "@/lib/api/productivity";

import { axisBucket, metricsAsSeries } from "../_components/chart-data";
import { DrilldownTable, type DrilldownColumn } from "../_components/drilldown-table";
import { formatNumber, formatTimestamp } from "../_components/format";
import { Panel } from "../_components/panel";
import { Picker } from "../_components/picker";
import { InsightPanel } from "../_components/insights/insight-panel";
import { insightProps } from "../_components/insights/insight-props";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";
import { SummaryStrip } from "../_components/summary-strip";

export default function ProductivityOutputPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell show={{ grain: true, repo: true }}>
        {(ctx) => <Output ctx={ctx} />}
      </ProductivityShell>
    </Suspense>
  );
}

const OUTPUT_KEYS = [
  "prs_opened",
  "prs_merged",
  "median_hours_to_merge",
  "merged_lines_changed",
  "reviews_per_pr_mean",
  "comments_per_pr_mean",
  "prs_reviewed_for_others",
  "issues_opened",
] as const;

const SERIES = [
  { key: "prs_opened", label: "PRs opened" },
  { key: "prs_merged", label: "PRs merged" },
  { key: "issues_opened", label: "Issues opened" },
];

type StateFilter = "" | PrState;

function StateBadge({ state }: { state: PrState }) {
  if (state === "open") return <Badge variant="surface-info">{state}</Badge>;
  if (state === "merged") return <Badge variant="surface-success">{state}</Badge>;
  return (
    <Badge variant="outline" className="relative">
      <span aria-hidden className="absolute inset-0 bg-muted" />
      <span className="relative text-muted-foreground">{state}</span>
    </Badge>
  );
}

function Output({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, canViewOthers } = ctx;
  const scope = filters.people;
  const { data: catalogue } = useProductivityMetrics();
  const summary = useProductivitySummary(scope, win, ready);
  const series = useProductivityTimeseries(
    scope,
    { ...win, grain: filters.grain, metrics: SERIES.map((s) => s.key), group: "all" },
    ready,
  );
  const chart = useMemo(() => metricsAsSeries(series.data, SERIES), [series.data]);
  const [state, setState] = useState<StateFilter>("");

  const columns: DrilldownColumn<PrItem>[] = [
    {
      key: "pr",
      header: "Pull request",
      primary: true,
      className: "min-w-64 max-w-md",
      cell: (r) => (
        <a
          href={r.url}
          target="_blank"
          rel="noreferrer"
          className="line-clamp-2 text-interactive underline-offset-2 hover:underline"
        >
          {r.repo}#{r.number} {r.title}
        </a>
      ),
    },
    ...(canViewOthers
      ? [
          {
            key: "author",
            header: "Author",
            cell: (r: PrItem) => (r.user_id ? labelFor(r.user_id) : (r.author_login ?? "—")),
          },
        ]
      : []),
    {
      key: "state",
      header: "State",
      cell: (r) => (
        <StateBadge state={r.state} />
      ),
    },
    { key: "opened", header: "Opened", className: "whitespace-nowrap", cell: (r) => formatTimestamp(r.created_at) },
    { key: "merged", header: "Merged", className: "whitespace-nowrap", cell: (r) => formatTimestamp(r.merged_at) },
    { key: "lines", header: "Lines", align: "right", cell: (r) => formatNumber(r.lines_changed) },
    { key: "reviews", header: "Reviews", align: "right", cell: (r) => formatNumber(r.reviews) },
    { key: "comments", header: "Comments", align: "right", cell: (r) => formatNumber(r.comments) },
    {
      key: "agent",
      header: "Agent-marked",
      cell: (r) => (r.agent_marked === null ? "—" : r.agent_marked ? "Yes" : "No"),
    },
  ];

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-2">
      <SummaryStrip
        title="Output"
        keys={OUTPUT_KEYS}
        data={summary.data}
        error={summary.error}
        loading={!ready || summary.isLoading}
        onRetry={() => void summary.mutate()}
        labelFor={labelFor}
        catalogue={catalogue?.metrics}
      />
      <Panel
        title="PRs and issues over time"
        description="Requires a GitHub login mapped to each person."
        loading={!ready || (series.isLoading && !series.data)}
        error={series.error ?? null}
        onRetry={() => void series.mutate()}
        empty={!!series.data && chart.xLabels.length === 0}
      >
        <LineChart
          data={chart}
          bucket={axisBucket(filters.grain, chart.xLabels.length)}
          height={220}
        />
      </Panel>
      <InsightPanel panel="review" className="xl:col-span-2" {...insightProps(ctx)} />
      <div className="xl:col-span-2">
        <DrilldownTable
          title="Pull requests"
          kind="prs"
          scope={scope}
          window={win}
          filters={{ repo: filters.repo, state: state || undefined }}
          columns={columns}
          rowKey={(r) => `${r.repo}#${r.number}`}
          enabled={ready}
          actions={
            <Picker
              label="State"
              value={state}
              options={["", "open", "merged", "closed"] as const}
              optionLabel={(s) => s || "Any"}
              onChange={setState}
            />
          }
          emptyTitle="No pull requests in this window"
        />
      </div>
    </div>
  );
}
