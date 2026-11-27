"use client";

import type { ProductivityMetricDef, SummaryPerson } from "@/lib/api/productivity";
import { describe, formatValue, summaryLabel, summaryUnit } from "@/lib/productivity-metrics";
import { cn } from "@/lib/utils";

import { MetricInfo } from "./metric-info";

interface Props {
  person: SummaryPerson;
  keys: readonly string[];
  catalogue?: ProductivityMetricDef[];
}

/** Headline metric cards for one person. Every figure uses one size. */
export function SummaryCards({ person, keys, catalogue }: Props) {
  if (keys.length === 0) return null;
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {keys.map((key) => (
        <MetricCard
          key={key}
          person={person}
          metricKey={key}
          catalogue={catalogue}
        />
      ))}
    </div>
  );
}

function MetricCard({
  person,
  metricKey,
  catalogue,
  className,
}: {
  person: SummaryPerson;
  metricKey: string;
  catalogue?: ProductivityMetricDef[];
  className?: string;
}) {
  return (
    <div
      data-testid={`card-${metricKey}`}
      className={cn(
        "min-w-0 rounded-lg border border-foreground/70 bg-bg-surface p-4",
        className,
      )}
    >
      <div className="text-caption text-muted-foreground">
        <MetricInfo label={summaryLabel(metricKey)} description={describe(metricKey, catalogue)} wrap />
      </div>
      <div className="mt-1 feel-tabular font-heading text-h3 text-foreground">
        {formatValue(person.metrics[metricKey], summaryUnit(metricKey))}
      </div>
    </div>
  );
}
