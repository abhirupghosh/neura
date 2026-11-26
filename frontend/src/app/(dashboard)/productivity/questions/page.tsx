"use client";

import { Suspense, useMemo, useState } from "react";

import { LineChart } from "@/components/charts/line";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useProductivityBreakdown,
  useProductivityMetrics,
  useProductivitySummary,
  useProductivityTimeseries,
  type QuestionItem,
} from "@/lib/api/productivity";

import { axisBucket, metricsAsSeries, sumBreakdown } from "../_components/chart-data";
import { DrilldownTable, type DrilldownColumn } from "../_components/drilldown-table";
import { formatDuration, formatTimestamp, truncate } from "../_components/format";
import { Panel } from "../_components/panel";
import { Picker } from "../_components/picker";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";
import { SummaryStrip } from "../_components/summary-strip";

export default function ProductivityQuestionsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell show={{ grain: true }}>{(ctx) => <Questions ctx={ctx} />}</ProductivityShell>
    </Suspense>
  );
}

const QUESTION_KEYS = [
  "agent_questions_asked",
  "questions_per_100_prompts",
  "questions_answered_pct",
  "question_answer_latency_median_min",
  "picked_first_option_pct",
  "plan_approvals",
] as const;

const SERIES = [
  { key: "agent_questions_asked", label: "Asked" },
  { key: "agent_questions_answered", label: "Answered" },
];

type AnsweredFilter = "any" | "yes" | "no";

function Questions({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, canViewOthers } = ctx;
  const scope = filters.people;
  const { data: catalogue } = useProductivityMetrics();
  const summary = useProductivitySummary(scope, win, ready);
  const series = useProductivityTimeseries(
    scope,
    { ...win, grain: filters.grain, metrics: SERIES.map((s) => s.key), group: "all" },
    ready,
  );
  const byTool = useProductivityBreakdown(scope, { dim: "question_tool", ...win }, ready);
  const toolTotals = useMemo(() => sumBreakdown(byTool.data?.rows), [byTool.data]);
  const chart = useMemo(() => metricsAsSeries(series.data, SERIES), [series.data]);

  const [tool, setTool] = useState("");
  const [answered, setAnswered] = useState<AnsweredFilter>("any");
  const toolOptions = useMemo(() => ["", ...toolTotals.map((t) => t.key)], [toolTotals]);

  const columns: DrilldownColumn<QuestionItem>[] = [
    { key: "ts", header: "When", className: "whitespace-nowrap", cell: (r) => formatTimestamp(r.ts) },
    ...(canViewOthers
      ? [{ key: "user", header: "Person", cell: (r: QuestionItem) => labelFor(r.user_id) }]
      : []),
    { key: "tool", header: "Tool", cell: (r) => <code className="text-xs">{r.tool}</code> },
    {
      key: "question",
      header: "Question",
      primary: true,
      className: "min-w-64 max-w-md",
      cell: (r) => <span className="line-clamp-2">{truncate(r.question_preview, 200)}</span>,
    },
    {
      key: "answer",
      header: "Answer",
      className: "min-w-48 max-w-sm",
      cell: (r) =>
        r.answered ? (
          <span className="line-clamp-2">
            {r.picked_first_option ? (
              <Badge variant="outline" className="mr-1">
                <span className="text-xs">1st option</span>
              </Badge>
            ) : null}
            {truncate(r.answer_preview, 160)}
          </span>
        ) : (
          <span className="text-muted-foreground">Unanswered</span>
        ),
    },
    {
      key: "latency",
      header: "Latency",
      align: "right",
      cell: (r) => formatDuration(r.answer_latency_sec),
    },
  ];

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4 xl:grid-cols-2">
      <SummaryStrip
        title="Question rates"
        keys={QUESTION_KEYS}
        data={summary.data}
        error={summary.error}
        loading={!ready || summary.isLoading}
        onRetry={() => void summary.mutate()}
        labelFor={labelFor}
        catalogue={catalogue?.metrics}
      />

      <Panel
        title="Questions over time"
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

      <div className="xl:col-span-2">
        <DrilldownTable
          title="Agent questions"
          description="Questions agents asked, paired with the answer."
          kind="questions"
          scope={scope}
          window={win}
          filters={{
            tool: tool || undefined,
            answered: answered === "any" ? undefined : answered === "yes",
          }}
          columns={columns}
          rowKey={(r) => r.id}
          enabled={ready}
          actions={
            <>
              <Picker
                label="Tool"
                value={tool}
                options={toolOptions}
                optionLabel={(t) => t || "Any"}
                onChange={setTool}
              />
              <Picker
                label="Answered"
                value={answered}
                options={["any", "yes", "no"] as const}
                optionLabel={(a) => (a === "any" ? "Any" : a === "yes" ? "Answered" : "Unanswered")}
                onChange={setAnswered}
              />
            </>
          }
          emptyTitle="No agent questions in this window"
        />
      </div>
    </div>
  );
}
