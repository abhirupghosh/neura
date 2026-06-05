"use client";

/**
 * Faceted filter rail. Sits inside the Catalog lens content (not the
 * shell's lens rail). Each facet shows the count of components that would
 * match if its checkbox were toggled on (and the other facets stayed as
 * they are).
 *
 * Responsive behavior:
 *   - `>=md` — renders as a 224px desktop aside with stacked checkbox lists.
 *   - `<md`  — renders as a horizontal chip-bar (`FilterChipBar`) so phone
 *     users keep all facets visible while sacrificing the secondary count
 *     column. The chip bar swipe-scrolls horizontally and keeps the
 *     "Clear all" button parked at the right edge.
 *
 * Both surfaces share the same `state` + `dispatch` and emit the same
 * actions, so SWR caches and downstream consumers can stay agnostic.
 */

import { Sparkles, X } from "lucide-react";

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
      className="hidden w-[224px] shrink-0 self-start rounded-xl border bg-card/40 p-4 md:block"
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
              <Sparkles className="size-3 text-surface-success-foreground" />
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

/**
 * Horizontal chip-bar rendered on `<md` viewports as the mobile equivalent
 * of `FilterRail`. Each chip toggles a single facet; the bar
 * swipe-scrolls horizontally so the entire facet vocabulary stays
 * one-tap reachable without consuming any vertical real estate from the
 * grid below.
 *
 * Counts are appended in parentheses inline rather than as a separate
 * column to keep each chip compact. Disabled (zero-count, unchecked)
 * facets are omitted from the bar entirely so the visual noise stays
 * proportional to what's actually in the catalog.
 */
export function FilterChipBar({
  state,
  dispatch,
  isFiltered,
  facetCounts,
}: Props) {
  return (
    <div
      role="toolbar"
      aria-label="Filter components"
      data-testid="catalog-filter-chipbar"
      className={cn(
        "-mx-1 flex items-center gap-2 overflow-x-auto px-1 py-1 md:hidden",
        // Hide native scrollbar but stay scrollable. Standard pattern from
        // shadcn carousel.
        "[scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
      )}
    >
      <ChipGroupLabel>Category</ChipGroupLabel>
      {COMPONENT_CATEGORIES.map((cat) => {
        const count = facetCounts.categories.get(cat) ?? 0;
        const checked = state.categories.has(cat);
        if (!checked && count === 0) return null;
        return (
          <FilterChip
            key={cat}
            label={`${prettyCategory(cat)} (${count})`}
            checked={checked}
            onClick={() => dispatch({ type: "toggle_category", value: cat })}
            testId={`chip-category-${cat}`}
          />
        );
      })}

      <ChipDivider />
      <ChipGroupLabel>Status</ChipGroupLabel>
      {BLOCK_STATUSES.map((s) => {
        const count = facetCounts.statuses.get(s) ?? 0;
        const checked = state.statuses.has(s);
        if (!checked && count === 0) return null;
        return (
          <FilterChip
            key={s}
            label={`${s} (${count})`}
            checked={checked}
            onClick={() => dispatch({ type: "toggle_status", value: s })}
            testId={`chip-status-${s}`}
          />
        );
      })}

      <ChipDivider />
      <FilterChip
        label={
          <span className="flex items-center gap-1">
            <Sparkles className="size-3 text-surface-success-foreground" />
            Live ({facetCounts.hasLive})
          </span>
        }
        checked={state.hasLive}
        onClick={() => dispatch({ type: "toggle_has_live" })}
        testId="chip-has-live"
      />

      {isFiltered ? (
        <button
          type="button"
          onClick={() => dispatch({ type: "clear" })}
          data-testid="catalog-clear-filters-mobile"
          className={cn(
            "ml-1 inline-flex shrink-0 items-center gap-1 rounded-full border border-input bg-background px-3 py-1.5 text-xs font-medium text-foreground hover:bg-accent",
          )}
        >
          <X className="size-3" />
          Clear
        </button>
      ) : null}
    </div>
  );
}

function ChipGroupLabel({ children }: { children: React.ReactNode }) {
  return (
    <span className="shrink-0 px-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/80">
      {children}
    </span>
  );
}

function ChipDivider() {
  return <span aria-hidden className="h-4 w-px shrink-0 bg-border" />;
}

interface FilterChipProps {
  label: React.ReactNode;
  checked: boolean;
  onClick: () => void;
  testId?: string;
}

function FilterChip({ label, checked, onClick, testId }: FilterChipProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={onClick}
      data-testid={testId}
      className={cn(
        // Touch target ≥ 36px tall — passes accessibility minimum for thumb
        // reach on phones.
        "inline-flex h-9 shrink-0 items-center gap-1 rounded-full border px-3 text-xs capitalize transition-colors",
        checked
          ? "border-foreground bg-foreground text-background"
          : "border-input bg-background text-foreground hover:bg-accent",
      )}
    >
      {label}
    </button>
  );
}
