"use client";

import { useMemo, type ReactNode } from "react";


import { useProductivityBreakdown, useProductivityPeople } from "@/lib/api/productivity";

import { categoricalColor, ORG_TOTAL_COLOR } from "./chart-data";
import { FilterBar, type FilterBarShow } from "./filter-bar";
import { ProductivityTabs } from "./productivity-tabs";
import {
  usePersonLabel,
  useProductivityFilters,
  type ProductivityFiltersApi,
} from "./use-productivity-filters";

export interface ProductivityContext extends ProductivityFiltersApi {
  labelFor: (userId: string) => string;
  /**
   * One colour per person on every tab: palette slot = the person's index
   * in the (email-sorted) people list, so filtering to a subset never
   * repaints anyone. `ALL` (org total) is neutral.
   */
  colorFor: (userId: string) => string;
}

interface Props {
  show?: FilterBarShow;
  children: (ctx: ProductivityContext) => ReactNode;
}

const NO_SHOW: FilterBarShow = {};

/**
 * Page chrome shared by every `/productivity` tab: heading, tab strip,
 * the one filter bar, and the scope notice. Pages render their content
 * through `children(ctx)` so they read the same clamped filters.
 */
export function ProductivityShell({ show = NO_SHOW, children }: Props) {
  const api = useProductivityFilters();
  const labelFor = usePersonLabel(api.ownUserId);
  const { data: peopleData } = useProductivityPeople(api.canViewOthers);

  const { filters, window, ready } = api;
  const { data: repoRows } = useProductivityBreakdown(
    filters.people,
    { dim: "repo", ...window },
    ready && Boolean(show.repo),
  );
  const { data: toolRows } = useProductivityBreakdown(
    filters.people,
    { dim: "tool", ...window },
    ready && Boolean(show.tool),
  );
  const repoOptions = useMemo(() => distinctKeys(repoRows?.rows), [repoRows]);
  const toolOptions = useMemo(() => distinctKeys(toolRows?.rows), [toolRows]);

  const colorFor = useMemo(() => {
    const order = new Map((peopleData?.people ?? []).map((p, i) => [p.user_id, i]));
    return (userId: string) =>
      userId === "ALL" ? ORG_TOTAL_COLOR : categoricalColor(order.get(userId) ?? 0);
  }, [peopleData]);

  const ctx: ProductivityContext = { ...api, labelFor, colorFor };

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <header>
        <h1 className="font-serif text-2xl font-medium">Productivity</h1>
        <p className="text-sm text-muted-foreground [text-wrap:pretty]">
          {api.canViewOthers
            ? "AI-assisted engineering effort and output, for you or anyone on the team. Measures, not scores."
            : "Your AI-assisted engineering effort and output over time. Measures, not scores."}
        </p>
      </header>

      <ProductivityTabs query={api.sharedQuery} />

      <FilterBar
        filters={filters}
        onChange={(patch) => api.setFilters(patch)}
        canViewOthers={api.canViewOthers}
        ownUserId={api.ownUserId}
        people={peopleData?.people ?? []}
        labelFor={labelFor}
        show={show}
        repoOptions={repoOptions}
        toolOptions={toolOptions}
      />

      {api.scopeNotice ? (
        <p
          role="status"
          className="rounded-xl border border-dashed px-3 py-2 text-xs text-muted-foreground [text-wrap:pretty]"
        >
          Showing your own data. Viewing other people requires an admin role, so the people in
          this link were not applied.
        </p>
      ) : null}

      {children(ctx)}
    </div>
  );
}

function distinctKeys(rows: { key: string }[] | undefined): string[] {
  if (!rows) return [];
  return Array.from(new Set(rows.map((r) => r.key).filter(Boolean))).sort();
}
