"use client";

import type { ProductivityMetricDef, ProductivitySummaryResponse } from "@/lib/api/productivity";

import { ComparisonTable } from "./comparison-table";
import { Panel } from "./panel";
import { SummaryCards } from "./summary-cards";

interface Props {
  title: string;
  keys: readonly string[];
  data: ProductivitySummaryResponse | undefined;
  error: Error | undefined;
  loading: boolean;
  onRetry: () => void;
  labelFor: (userId: string) => string;
  catalogue?: ProductivityMetricDef[];
}

/** Summary keys for the scope: cards for one person, a comparison table for several. */
export function SummaryStrip({ title, keys, data, error, loading, onRetry, labelFor, catalogue }: Props) {
  const people = data?.people ?? [];
  return (
    <Panel
      title={title}
      loading={loading && !data}
      error={error ?? null}
      onRetry={onRetry}
      empty={!!data && people.length === 0}
      skeletonClassName="h-28"
    >
      {people.length === 1 ? (
        <SummaryCards person={people[0]} keys={keys} catalogue={catalogue} />
      ) : (
        <ComparisonTable people={people} labelFor={labelFor} keys={keys} catalogue={catalogue} />
      )}
    </Panel>
  );
}
