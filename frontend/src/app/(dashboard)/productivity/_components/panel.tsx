"use client";

import type { ReactNode } from "react";

import { DataLoadError } from "@/components/ui/data-load-error";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

interface Props {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  loading?: boolean;
  error?: Error | null;
  /** What failed to load, for the error copy. */
  what?: string;
  onRetry?: () => void;
  empty?: boolean;
  emptyTitle?: string;
  emptyDescription?: string;
  /** Skeleton height while loading. */
  skeletonClassName?: string;
  /** Heading and body only, so a long table does not compete with the cards above it. */
  plain?: boolean;
  /** Shrink the plain surface to the table instead of stretching it across the page. */
  hug?: boolean;
  className?: string;
  children?: ReactNode;
}

/**
 * Card for one chart or table. Owns the loading / error / empty states so
 * every panel on every tab reads the same way.
 */
export function Panel({
  title,
  description,
  actions,
  loading,
  error,
  what,
  onRetry,
  empty,
  emptyTitle = "Nothing in this window",
  emptyDescription = "Try a longer range or different filters.",
  skeletonClassName = "h-56",
  plain = false,
  hug = false,
  className,
  children,
}: Props) {
  let body: ReactNode;
  if (error) {
    body = (
      <DataLoadError
        what={what ?? title.toLowerCase()}
        onRetry={onRetry}
        detail={statusOf(error)}
      />
    );
  } else if (loading) {
    body = <Skeleton data-testid="panel-skeleton" className={cn("w-full", skeletonClassName)} />;
  } else if (empty) {
    body = <EmptyState variant="bare" title={emptyTitle} description={emptyDescription} />;
  } else {
    body = children;
  }
  return (
    <section
      aria-label={title}
      className={cn("min-w-0", plain ? "" : "rounded-2xl border bg-card p-4", className)}
    >
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold [text-wrap:balance]">{title}</h2>
          {description ? (
            <p className="text-xs text-muted-foreground [text-wrap:pretty]">{description}</p>
          ) : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {plain ? (
        <div
          className={cn(
            "overflow-hidden rounded-lg border border-border bg-card",
            hug && "w-max max-w-full",
          )}
        >
          {body}
        </div>
      ) : (
        body
      )}
    </section>
  );
}

function statusOf(error: Error): string | undefined {
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" ? `HTTP ${status}` : undefined;
}
