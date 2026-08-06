"use client";

import * as React from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon-registry";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";

/**
 * Loud, in-content error state shown when a backend-backed read fails — the
 * "fail loud" counterpart to the old silent fixture fallback. Replaces the data
 * area (board / list / table) with a clear message + Retry, so a backend outage
 * is never mistaken for real (empty or stale) data.
 */
export interface DataLoadErrorProps {
  /** What failed to load, e.g. "tickets" / "connectors". */
  what: string;
  /** Retry handler — re-runs the failed fetch. */
  onRetry?: () => void;
  /** Optional technical detail (status / message) for the description line. */
  detail?: string;
  className?: string;
}

export function DataLoadError({
  what,
  onRetry,
  detail,
  className,
}: DataLoadErrorProps) {
  return (
    <Empty className={className} role="alert" data-slot="data-load-error">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon slug="alert-triangle" className="text-tone-warning-text" aria-hidden />
        </EmptyMedia>
        <EmptyTitle>Couldn&rsquo;t reach the backend</EmptyTitle>
        <EmptyDescription>
          We couldn&rsquo;t load {what}. This is a live connection error, not
          empty data{detail ? ` (${detail})` : ""}.
        </EmptyDescription>
      </EmptyHeader>
      {onRetry ? (
        <EmptyContent>
          <Button size="sm" variant="secondary" onClick={onRetry}>
            Retry
          </Button>
        </EmptyContent>
      ) : null}
    </Empty>
  );
}
