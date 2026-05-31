/**
 * Barrel export for the in-repo SVG chart library used by
 * `/transcripts/analytics` and `/transcripts/[id]` (NEURA-652).
 *
 * Importing from `@/app/(dashboard)/transcripts/_components/charts`
 * gives you all the charts + the shared helpers in one go.
 */

export { AreaChart } from "./area";
export { ChartEmptyState } from "./chart-empty-state";
export { GanttChart, __buildGanttRows } from "./gantt";
export type { GanttChartProps, GanttEventInput } from "./gantt";
export { Heatmap } from "./heatmap";
export { LineChart } from "./line";
export { StackedBarChart } from "./stacked-bar";
export { useResizeWidth } from "./use-resize-width";
export {
  BAR_RADIUS,
  CHART_MARGIN,
  ERROR_COLOR,
  GHOST_COLOR,
  GRID_STROKE,
  LABEL_FILL,
  SERIES_PALETTE,
  formatBucketLabel,
  formatMetricLabel,
  niceMax,
  pivotAggToChart,
  seriesColor,
  seriesTotal,
  stackTotal,
  yTicks,
  type ChartDatum,
  type ChartSeries,
} from "./chart-shared";
