"use client";

import { RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { cn } from "@/lib/utils";

interface CompiledTruthStaleBannerProps {
  compiledTruthDirty: boolean;
  lastRefreshAt: Date | string | null;
  debounceWindowSeconds?: number;
  className?: string;
}

export function CompiledTruthStaleBanner({
  compiledTruthDirty,
  lastRefreshAt,
  debounceWindowSeconds = 60,
  className,
}: CompiledTruthStaleBannerProps) {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!compiledTruthDirty) {
      return;
    }
    const interval = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(interval);
  }, [compiledTruthDirty]);

  const refreshTime = useMemo(() => parseRefreshTime(lastRefreshAt), [lastRefreshAt]);
  const lastRefreshDuration = formatElapsedDuration(refreshTime, now);
  const elapsedWindowSeconds =
    refreshTime === null
      ? 0
      : Math.max(0, Math.floor((now - refreshTime) / 1000));
  const cappedElapsedWindowSeconds = Math.min(debounceWindowSeconds, elapsedWindowSeconds);
  const remainingSeconds = Math.max(0, debounceWindowSeconds - cappedElapsedWindowSeconds);
  const progress =
    debounceWindowSeconds <= 0
      ? 100
      : Math.min(100, (cappedElapsedWindowSeconds / debounceWindowSeconds) * 100);

  if (!compiledTruthDirty) {
    return null;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        "rounded-md border border-surface-info-border bg-surface-info px-3 py-2",
        "text-sm text-surface-info-foreground shadow-sm",
        "animate-pulse transition-colors duration-100 motion-reduce:animate-none motion-reduce:transition-none",
        className
      )}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <RefreshCw
          className="size-4 shrink-0 motion-safe:animate-spin motion-reduce:animate-none"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <p className="font-medium">
            Updating from new signals - last refresh {lastRefreshDuration} ago
          </p>
        </div>
        <span className="text-xs font-medium tabular-nums">
          Refresh starts in {remainingSeconds}s
        </span>
      </div>
      <div className="mt-2 h-1 overflow-hidden rounded-full bg-background/70">
        <div
          className="h-full rounded-full bg-surface-info-foreground transition-[width] duration-100 motion-reduce:transition-none"
          style={{ width: `${progress}%` }}
        />
      </div>
    </div>
  );
}

function parseRefreshTime(value: Date | string | null): number | null {
  if (value === null) {
    return null;
  }
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value.getTime();
  }
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

function formatElapsedDuration(refreshTime: number | null, now: number): string {
  if (refreshTime === null) {
    return "unknown";
  }
  const seconds = Math.max(0, Math.floor((now - refreshTime) / 1000));
  if (seconds < 60) {
    return `${seconds}s`;
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `${minutes}m`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours}h`;
  }
  return `${Math.floor(hours / 24)}d`;
}
