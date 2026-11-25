"use client";

import { Fragment } from "react";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { ProductivityMetricDef, SummaryPerson } from "@/lib/api/productivity";
import {
  SUMMARY_GROUPS,
  SUMMARY_METRICS,
  describe,
  formatValue,
  summaryLabel,
  summaryUnit,
  type SummaryGroup,
} from "@/lib/productivity-metrics";
import { cn } from "@/lib/utils";

import { MetricInfo } from "./metric-info";

interface Props {
  people: SummaryPerson[];
  labelFor: (userId: string) => string;
  /** Restrict to these keys (in order); default: every summary key, grouped. */
  keys?: readonly string[];
  /** Drop keys already shown as headline cards, so the table does not repeat them. */
  omit?: readonly string[];
  /** One person: keep each value next to its metric instead of spanning the page. */
  fit?: boolean;
  catalogue?: ProductivityMetricDef[];
}

/**
 * Metrics as rows, people as columns — the workbook's summary sheet.
 * The metric column is sticky so wide teams scroll sideways on mobile.
 */
export function ComparisonTable({ people, labelFor, keys, catalogue, omit, fit = false }: Props) {
  const hidden = new Set(omit ?? []);
  const groups: { group: SummaryGroup | null; keys: string[] }[] = (
    keys
      ? [{ group: null, keys: [...keys].filter((k) => !hidden.has(k)) }]
      : SUMMARY_GROUPS.map((g) => ({
          group: g,
          keys: Object.entries(SUMMARY_METRICS)
            .filter(([k, m]) => m.group === g && !hidden.has(k))
            .map(([k]) => k),
        }))
  ).filter((g) => g.keys.length > 0);

  return (
    <Table
      data-testid="comparison-table"
      className={fit ? "w-max" : undefined}
      containerClassName={fit ? "w-max max-w-full" : undefined}
    >
      <TableHeader>
        <TableRow>
          <TableHead className="sticky left-0 z-10 min-w-40 bg-card">Metric</TableHead>
          {people.map((p) => (
            <TableHead
              key={p.user_id}
              className={cn(fit ? "w-24" : "min-w-20", "text-right")}
              title={p.email ?? p.user_id}
            >
              {labelFor(p.user_id)}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {groups.map(({ group, keys: rowKeys }) => (
          <Fragment key={group ?? "all"}>
            {group ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={people.length + 1}
                  className="sticky left-0 bg-card pt-4 text-xs font-semibold uppercase tracking-wide text-muted-foreground"
                >
                  {group}
                </TableCell>
              </TableRow>
            ) : null}
            {rowKeys.map((key) => (
              <TableRow key={key}>
                <TableCell className="sticky left-0 z-10 bg-card text-sm">
                  <MetricInfo label={summaryLabel(key)} description={describe(key, catalogue)} />
                </TableCell>
                {people.map((p) => (
                  <TableCell
                    key={p.user_id}
                    className="text-right"
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {formatValue(p.metrics[key], summaryUnit(key))}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </Fragment>
        ))}
      </TableBody>
    </Table>
  );
}
