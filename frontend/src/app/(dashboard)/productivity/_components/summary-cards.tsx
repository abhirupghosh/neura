"use client";

import type { ProductivityMetricDef, SummaryPerson } from "@/lib/api/productivity";
import { describe, formatValue, summaryLabel, summaryUnit } from "@/lib/productivity-metrics";

import { MetricInfo } from "./metric-info";

interface Props {
  person: SummaryPerson;
  keys: readonly string[];
  catalogue?: ProductivityMetricDef[];
}

/** Headline metric cards for one person. */
export function SummaryCards({ person, keys, catalogue }: Props) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
      {keys.map((key) => (
        <div key={key} data-testid={`card-${key}`} className="min-w-0 rounded-2xl border bg-card p-4">
          <div className="text-xs text-muted-foreground">
            <MetricInfo label={summaryLabel(key)} description={describe(key, catalogue)} wrap />
          </div>
          <div className="mt-1 text-2xl font-semibold" style={{ fontVariantNumeric: "tabular-nums" }}>
            {formatValue(person.metrics[key], summaryUnit(key))}
          </div>
        </div>
      ))}
    </div>
  );
}
