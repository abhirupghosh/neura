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

/** Headline metric cards for one person. The first key is the primary figure. */
export function SummaryCards({ person, keys, catalogue }: Props) {
  const [lead, ...rest] = keys;
  if (!lead) return null;
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-6">
      <MetricCard
        person={person}
        metricKey={lead}
        catalogue={catalogue}
        className="sm:col-span-3"
        figureClassName="mt-3 text-h2"
      />
      {rest.map((key) => (
        <MetricCard
          key={key}
          person={person}
          metricKey={key}
          catalogue={catalogue}
          figureClassName="mt-1 text-h3"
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
  figureClassName,
}: {
  person: SummaryPerson;
  metricKey: string;
  catalogue?: ProductivityMetricDef[];
  className?: string;
  figureClassName: string;
}) {
  return (
    <div
      data-testid={`card-${metricKey}`}
      className={cn(
        "min-w-0 rounded-lg border border-border bg-bg-surface p-4",
        className,
      )}
    >
      <div className="text-caption text-muted-foreground">
        <MetricInfo label={summaryLabel(metricKey)} description={describe(metricKey, catalogue)} wrap />
      </div>
      <div className={cn("feel-tabular font-heading text-foreground", figureClassName)}>
        {formatValue(person.metrics[metricKey], summaryUnit(metricKey))}
      </div>
    </div>
  );
}
