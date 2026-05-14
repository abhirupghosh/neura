"use client";

/**
 * Faceted filter rail. Sits inside the Catalog lens content (not the
 * shell's lens rail). Each facet shows the count of components that would
 * match if its checkbox were toggled on (and the other facets stayed as
 * they are).
 */

import { Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import type { BlockStatus, ComponentCategory } from "@/lib/design-system/types";

import {
  BLOCK_STATUSES,
  COMPONENT_CATEGORIES,
  type CatalogAction,
  type CatalogState,
} from "./use-catalog-state";

interface Props {
  state: CatalogState;
  dispatch: React.Dispatch<CatalogAction>;
  isFiltered: boolean;
  facetCounts: {
    categories: Map<ComponentCategory, number>;
    statuses: Map<BlockStatus, number>;
    hasLive: number;
  };
}

export function FilterRail({ state, dispatch, isFiltered, facetCounts }: Props) {
  return (
    <aside
      aria-label="Filter components"
      className="w-[224px] shrink-0 self-start rounded-xl border bg-card/40 p-4"
      data-testid="catalog-filter-rail"
    >
      <div className="flex items-center justify-between">
        <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          Filters
        </div>
        <Button
          type="button"
          variant="link"
          size="xs"
          className={cn(
            "h-auto p-0 text-xs",
            isFiltered ? "text-foreground" : "pointer-events-none text-muted-foreground/50",
          )}
          onClick={() => dispatch({ type: "clear" })}
          aria-disabled={!isFiltered}
          data-testid="catalog-clear-filters"
        >
          Clear all
        </Button>
      </div>

      <Section title="Category">
        {COMPONENT_CATEGORIES.map((cat) => {
          const count = facetCounts.categories.get(cat) ?? 0;
          const checked = state.categories.has(cat);
          return (
            <FacetRow
              key={cat}
              label={prettyCategory(cat)}
              count={count}
              checked={checked}
              onChange={() => dispatch({ type: "toggle_category", value: cat })}
              testId={`facet-category-${cat}`}
            />
          );
        })}
      </Section>

      <Separator className="my-3" />

      <Section title="Status">
        {BLOCK_STATUSES.map((s) => {
          const count = facetCounts.statuses.get(s) ?? 0;
          const checked = state.statuses.has(s);
          return (
            <FacetRow
              key={s}
              label={s}
              count={count}
              checked={checked}
              onChange={() => dispatch({ type: "toggle_status", value: s })}
              testId={`facet-status-${s}`}
            />
          );
        })}
      </Section>

      <Separator className="my-3" />

      <Section title="Rendition">
        <FacetRow
          label={
            <span className="flex items-center gap-1">
              <Sparkles className="size-3 text-emerald-500" />
              Has live rendition
            </span>
          }
          count={facetCounts.hasLive}
          checked={state.hasLive}
          onChange={() => dispatch({ type: "toggle_has_live" })}
          testId="facet-has-live"
        />
      </Section>
    </aside>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mt-3">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/80">
        {title}
      </div>
      <ul className="mt-1.5 flex flex-col gap-0.5">{children}</ul>
    </div>
  );
}

interface FacetRowProps {
  label: React.ReactNode;
  count: number;
  checked: boolean;
  onChange: () => void;
  testId?: string;
}

function FacetRow({ label, count, checked, onChange, testId }: FacetRowProps) {
  const disabled = !checked && count === 0;
  return (
    <li>
      <label
        className={cn(
          "flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-xs hover:bg-accent/60",
          checked && "bg-accent/60 font-medium text-foreground",
          disabled && "cursor-not-allowed opacity-50 hover:bg-transparent",
        )}
      >
        <input
          type="checkbox"
          className={cn(
            "size-3.5 cursor-pointer rounded border border-input bg-background accent-foreground",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1",
          )}
          checked={checked}
          onChange={onChange}
          disabled={disabled}
          aria-label={typeof label === "string" ? label : undefined}
          data-testid={testId}
        />
        <span className="flex-1 capitalize">{label}</span>
        <span
          className={cn(
            "tabular-nums text-[10px]",
            count === 0 ? "text-muted-foreground/40" : "text-muted-foreground",
          )}
        >
          {count}
        </span>
      </label>
    </li>
  );
}

function prettyCategory(c: ComponentCategory): string {
  return c.replace(/_/g, " ");
}
