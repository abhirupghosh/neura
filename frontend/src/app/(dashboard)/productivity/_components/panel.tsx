"use client";

import type { ReactNode } from "react";

import { DataLoadError } from "@/components/ui/data-load-error";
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
  /** Small uppercase label above the title, matching the insight cards. */
  kicker?: string;
  /** Skeleton height while loading. */
  skeletonClassName?: string;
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
  kicker,
  skeletonClassName = "h-56",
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
    body = (
      <div className="space-y-1">
        <p className="text-body-sm text-foreground/80">{emptyTitle}</p>
        {emptyDescription ? (
          <p className="text-body-sm text-foreground/70">{emptyDescription}</p>
        ) : null}
      </div>
    );
  } else {
    body = children;
  }
  return (
    <section
      aria-label={title}
      className={cn("min-w-0 rounded-2xl border border-foreground/70 bg-card p-4", className)}
    >
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          {kicker ? (
            <p className="text-xs font-medium uppercase tracking-wide text-foreground">{kicker}</p>
          ) : null}
          <h2 className="text-sm font-semibold [text-wrap:balance]">{title}</h2>
          {description ? (
            <p className="text-xs text-muted-foreground [text-wrap:pretty]">{description}</p>
          ) : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {body}
    </section>
  );
}

function statusOf(error: Error): string | undefined {
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" ? `HTTP ${status}` : undefined;
}
