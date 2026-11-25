"use client";

import { Suspense, useMemo } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { useProductivityMetrics, useProductivitySummary } from "@/lib/api/productivity";
import { HEADLINE_KEYS } from "@/lib/productivity-metrics";

import { ComparisonTable } from "./_components/comparison-table";
import { formatTimestamp } from "./_components/format";
import { InsightPanel } from "./_components/insights/insight-panel";
import { insightProps } from "./_components/insights/insight-props";
import { Panel } from "./_components/panel";
import { ProductivityShell, type ProductivityContext } from "./_components/productivity-shell";
import { SummaryCards } from "./_components/summary-cards";

export default function ProductivityOverviewPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell>{(ctx) => <Overview ctx={ctx} />}</ProductivityShell>
    </Suspense>
  );
}

function Overview({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready, labelFor, ownUserId } = ctx;
  const { data, error, isLoading, mutate } = useProductivitySummary(filters.people, win, ready);
  const { data: catalogue } = useProductivityMetrics();
  // The caller's own column first; otherwise keep the backend's order.
  const people = useMemo(() => {
    const list = data?.people ?? [];
    const own = list.filter((p) => p.user_id === ownUserId);
    return [...own, ...list.filter((p) => p.user_id !== ownUserId)];
  }, [data, ownUserId]);
  const single = people.length === 1 ? people[0] : undefined;

  return (
    <div className="flex flex-col gap-4">
      {data?.freshness?.computed_through ? (
        <p className="text-xs text-muted-foreground">
          Data through {formatTimestamp(data.freshness.computed_through)}
        </p>
      ) : null}

      {single ? (
        <SummaryCards person={single} keys={HEADLINE_KEYS} catalogue={catalogue?.metrics} />
      ) : null}

      <section aria-label="Insights" className="grid min-w-0 grid-cols-1 gap-4 lg:grid-cols-2">
        <InsightPanel panel="clarity" compact {...insightProps(ctx)} />
        <InsightPanel panel="sessions" compact {...insightProps(ctx)} />
      </section>

      <Panel
        plain={!!single}
        hug={!!single}
        title={single ? "All measures" : "Comparison"}
        description={
          single
            ? undefined
            : "Metrics as rows, people as columns. Hover the (i) for each definition."
        }
        loading={!ready || (isLoading && !data)}
        error={error ?? null}
        what="the productivity summary"
        onRetry={() => void mutate()}
        empty={!!data && people.length === 0}
        emptyDescription="No telemetry for this scope and range yet."
        skeletonClassName="h-96"
      >
        <ComparisonTable
          people={people}
          labelFor={labelFor}
          catalogue={catalogue?.metrics}
          omit={single ? HEADLINE_KEYS : undefined}
          fit={!!single}
        />
      </Panel>
    </div>
  );
}
