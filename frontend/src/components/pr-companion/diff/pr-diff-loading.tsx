import { Loader2 } from "lucide-react";

export function PrDiffLoading() {
  return (
    <output
      aria-label="Loading diff"
      aria-live="polite"
      className="grid gap-3 rounded-lg border bg-card p-4 lg:grid-cols-[260px_minmax(0,1fr)]"
    >
      <span className="block h-72 animate-pulse rounded-md border bg-muted" />
      <span className="block space-y-3">
        <span className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          Loading diff
        </span>
        <span className="block h-40 animate-pulse rounded-md border bg-muted" />
        <span className="block h-40 animate-pulse rounded-md border bg-muted" />
      </span>
    </output>
  );
}
