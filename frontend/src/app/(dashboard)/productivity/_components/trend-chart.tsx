"use client";

import { AreaChart } from "@/components/charts/area";
import type { ChartDatum } from "@/components/charts/chart-shared";
import { LineChart } from "@/components/charts/line";
import { StackedBarChart } from "@/components/charts/stacked-bar";
import type { ProductivityGrain } from "@/lib/api/productivity";
import type { TrendsChartType } from "@/lib/productivity-filters";

interface Props {
  type: TrendsChartType;
  data: ChartDatum;
  grain: ProductivityGrain;
  height?: number;
}

/** Switch between the shared line / area / bar charts. */
export function TrendChart({ type, data, grain, height = 240 }: Props) {
  if (type === "area") return <AreaChart data={data} bucket={grain} height={height} />;
  if (type === "bar") return <StackedBarChart data={data} bucket={grain} height={height} />;
  return <LineChart data={data} bucket={grain} height={height} />;
}
