"use client";

/**
 * Responsive card grid + lifecycle states (loading skeleton, empty,
 * error/503 callout). Only this file knows how to render the visual
 * fallbacks so the lens stays calm during data transitions.
 */

import { AlertCircle, FileSearch } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { DSComponent } from "@/lib/design-system/types";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import { cn } from "@/lib/utils";

import { ComponentCard } from "./component-card";

interface Props {
  components: DSComponent[] | undefined;
  isLoading: boolean;
  error: unknown;
  onClearFilters: () => void;
  hasFilters: boolean;
}

export function ComponentGrid({
  components,
  isLoading,
  error,
  onClearFilters,
  hasFilters,
}: Props) {
  if (error) {
    return <ErrorState error={error} />;
  }

  if (isLoading && (!components || components.length === 0)) {
    return <LoadingSkeleton />;
  }

  if (!components || components.length === 0) {
    return <EmptyState onClearFilters={onClearFilters} hasFilters={hasFilters} />;
  }

  return (
    <ul
      data-testid="catalog-grid"
      className={cn(
        "grid gap-4",
        "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4",
      )}
    >
      {components.map((c) => (
        <li key={c.id} className="flex">
          <div className="flex-1">
            <ComponentCard component={c} />
          </div>
        </li>
      ))}
    </ul>
  );
}

function LoadingSkeleton() {
  return (
    <ul
      data-testid="catalog-grid-loading"
      className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4"
    >
      {Array.from({ length: 8 }).map((_, i) => (
        <li
          key={i}
          className="overflow-hidden rounded-xl border bg-card shadow-sm"
        >
          <div className="aspect-[16/10] w-full animate-pulse bg-muted/60" />
          <div className="flex flex-col gap-2 p-4">
            <div className="h-3.5 w-1/2 animate-pulse rounded bg-muted/70" />
            <div className="h-3 w-3/4 animate-pulse rounded bg-muted/40" />
            <div className="mt-1 h-4 w-16 animate-pulse rounded bg-muted/40" />
          </div>
        </li>
      ))}
    </ul>
  );
}

function EmptyState({
  onClearFilters,
  hasFilters,
}: {
  onClearFilters: () => void;
  hasFilters: boolean;
}) {
  return (
    <div
      data-testid="catalog-empty"
      className="flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed bg-card/40 p-12 text-center"
    >
      <FileSearch className="size-8 text-muted-foreground" />
      <div>
        <div className="text-sm font-medium">No components match these filters</div>
        <p className="mt-1 text-xs text-muted-foreground">
          Try widening your search or removing a facet.
        </p>
      </div>
      {hasFilters ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onClearFilters}
          data-testid="catalog-empty-clear"
        >
          Clear filters
        </Button>
      ) : null}
    </div>
  );
}

function ErrorState({ error }: { error: unknown }) {
  const status =
    error instanceof DesignSystemFetchError ? error.status : undefined;
  const is503 = status === 503;

  return (
    <div
      data-testid="catalog-error"
      className="flex flex-col gap-2 rounded-xl border border-destructive/30 bg-destructive/5 p-6"
    >
      <div className="flex items-start gap-2">
        <AlertCircle className="mt-0.5 size-4 text-destructive" />
        <div className="text-sm font-medium text-destructive">
          {is503 ? "Live data unavailable" : "Could not load components"}
        </div>
      </div>
      <p className="ml-6 max-w-prose text-xs text-muted-foreground">
        {is503 ? (
          <>
            The <code className="font-mono">/design-system</code> route needs{" "}
            <code className="font-mono">DESIGN_SYSTEM_DATABASE_URL</code>{" "}
            configured on the backend. Copy the example block from{" "}
            <code className="font-mono">.env.example</code> and restart the
            FastAPI process.
          </>
        ) : (
          <>
            {(error as Error)?.message || "Unknown error."}{" "}
            {status ? <>(HTTP {status})</> : null}
          </>
        )}
      </p>
    </div>
  );
}
