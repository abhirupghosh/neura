"use client";

import { Suspense, useMemo, useState } from "react";

import { seriesColor } from "@/components/charts/chart-shared";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useProductivityBreakdown } from "@/lib/api/productivity";

import { sumBreakdown } from "../_components/chart-data";
import { formatNumber } from "../_components/format";
import { Panel } from "../_components/panel";
import { Segmented } from "../_components/picker";
import { ProductivityShell, type ProductivityContext } from "../_components/productivity-shell";

export default function ProductivityReposPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <ProductivityShell>{(ctx) => <Repos ctx={ctx} />}</ProductivityShell>
    </Suspense>
  );
}

const COLUMNS = [
  { key: "prompts", label: "Prompts", digits: 0 },
  { key: "sessions", label: "Sessions", digits: 0 },
  { key: "agent_hours", label: "Agent hours", digits: 1 },
  { key: "prs_merged", label: "PRs merged", digits: 0 },
  { key: "chars", label: "Chars typed", digits: 0 },
] as const;

const TOP_N = 12;

const UNATTRIBUTED = "(unattributed)";

type Dim = "repo" | "tool";

function Repos({ ctx }: { ctx: ProductivityContext }) {
  const { filters, window: win, ready } = ctx;
  const [dim, setDim] = useState<Dim>("repo");
  const { data, error, isLoading, mutate } = useProductivityBreakdown(
    filters.people,
    { dim, ...win },
    ready,
  );
  const totals = useMemo(
    () =>
      sumBreakdown(data?.rows).sort(
        (a, b) => (b.metrics.prompts ?? 0) - (a.metrics.prompts ?? 0),
      ),
    [data],
  );
  const top = totals.slice(0, TOP_N);
  const topMax = Math.max(1, ...top.map((t) => t.metrics.prompts ?? 0));
  const loading = !ready || (isLoading && !data);
  const empty = !!data && totals.length === 0;
  const dimLabel = dim === "repo" ? "Repo" : "Tool";

  const toggle = (
    <Segmented
      label="By"
      value={dim}
      options={["repo", "tool"] as const}
      optionLabel={(d) => (d === "repo" ? "Repo" : "Tool")}
      onChange={setDim}
    />
  );

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <Panel
        title={`Prompts by ${dimLabel.toLowerCase()}`}
        description={totals.length > TOP_N ? `Top ${TOP_N} of ${totals.length}.` : undefined}
        actions={toggle}
        loading={loading}
        error={error ?? null}
        onRetry={() => void mutate()}
        empty={empty}
      >
        {/* Ranked horizontal bars: repo names are long (worktree paths,
            `owner/name`) and a vertical bar chart's x axis collides them. */}
        <ol data-testid="repo-bars" className="flex flex-col gap-1.5">
          {top.map((t) => {
            const v = t.metrics.prompts ?? 0;
            return (
              <li
                key={t.key}
                className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)_3.5rem] items-center gap-3 text-xs sm:grid-cols-[minmax(0,16rem)_minmax(0,1fr)_4rem]"
              >
                <span className="truncate text-foreground/80" title={t.key || UNATTRIBUTED}>
                  {t.key || UNATTRIBUTED}
                </span>
                <span className="h-3 rounded-sm bg-muted">
                  <span
                    className="block h-full rounded-sm"
                    style={{ width: `${(v / topMax) * 100}%`, backgroundColor: seriesColor(0) }}
                  />
                </span>
                <span className="text-right" style={{ fontVariantNumeric: "tabular-nums" }}>
                  {formatNumber(v)}
                </span>
              </li>
            );
          })}
        </ol>
      </Panel>

      <Panel
        title={`${dimLabel} breakdown`}
        loading={loading}
        error={error ?? null}
        onRetry={() => void mutate()}
        empty={empty}
        skeletonClassName="h-72"
      >
        <Table data-testid="repo-table">
          <TableHeader>
            <TableRow>
              <TableHead>{dimLabel}</TableHead>
              {COLUMNS.map((c) => (
                <TableHead key={c.key} className="text-right">
                  {c.label}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {totals.map((t) => (
              <TableRow key={t.key}>
                <TableCell className="max-w-64 truncate font-medium" title={t.key}>
                  {t.key || UNATTRIBUTED}
                </TableCell>
                {COLUMNS.map((c) => (
                  <TableCell
                    key={c.key}
                    className="text-right"
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {formatNumber(t.metrics[c.key], c.digits, c.digits)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Panel>
    </div>
  );
}
