"use client";

import { AreaChart } from "@/components/charts/area";
import type { ChartDatum } from "@/components/charts/chart-shared";
import { LineChart } from "@/components/charts/line";
import { StackedBarChart } from "@/components/charts/stacked-bar";
import type { ProductivityGrain } from "@/lib/api/productivity";
import type { TrendsChartType } from "@/lib/productivity-filters";

import { axisBucket, zeroFillMissing } from "./chart-data";

interface Props {
  type: TrendsChartType;
  data: ChartDatum;
  grain: ProductivityGrain;
  height?: number;
  /** Legend totals only make sense for additive (`sum`) metrics. */
  hideTotals?: boolean;
}

/** Switch between the shared line / area / bar charts. */
export function TrendChart({ type, data, grain, height = 240, hideTotals = false }: Props) {
  const bucket = axisBucket(grain, data.xLabels.length);
  // Only the line chart can draw a gap for a missing ratio point.
  if (type === "area")
    return <AreaChart data={zeroFillMissing(data)} bucket={bucket} height={height} hideTotals={hideTotals} />;
  if (type === "bar")
    return (
      <StackedBarChart data={zeroFillMissing(data)} bucket={bucket} height={height} hideTotals={hideTotals} />
    );
  return <LineChart data={data} bucket={bucket} height={height} hideTotals={hideTotals} />;
}
