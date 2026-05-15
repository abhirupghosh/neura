import { Loader2 } from "lucide-react";

export function PrDiffLoading() {
  return (
    <div
      role="status"
      aria-label="Loading diff"
      className="grid gap-3 rounded-lg border bg-card p-4 lg:grid-cols-[260px_minmax(0,1fr)]"
    >
      <div className="h-72 animate-pulse rounded-md border bg-muted" />
      <div className="space-y-3">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          Loading diff...
        </div>
        <div className="h-40 animate-pulse rounded-md border bg-muted" />
        <div className="h-40 animate-pulse rounded-md border bg-muted" />
      </div>
    </div>
  );
}
