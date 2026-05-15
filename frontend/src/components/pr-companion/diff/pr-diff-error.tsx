import { AlertTriangle } from "lucide-react";

export function PrDiffError({ message }: { message?: string }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-lg border border-surface-error-border bg-surface-error px-4 py-3 text-sm text-surface-error-foreground"
    >
      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0">
        <p className="font-medium">Unable to load diff</p>
        <p className="mt-1 text-xs leading-5 opacity-80">
          {message || "The diff endpoint is unavailable. Try again shortly."}
        </p>
      </div>
    </div>
  );
}
