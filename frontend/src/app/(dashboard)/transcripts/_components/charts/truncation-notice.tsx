/**
 * "This chart is a prefix of the window you asked for."
 *
 * The `/agg/*` endpoints cap a response at `limit` rows (1000 by
 * default). Row count is buckets x dimensions, and `scope=org`
 * multiplies the dimension side by the number of users, so the cap is
 * reachable on an ordinary org read — 30 daily buckets x 40 engineers
 * is already 1200 rows.
 *
 * The server drops the *oldest* buckets (it sorts descending and the
 * repo reverses), so the series starts later than the window says.
 * Without this notice that is indistinguishable from "nobody was
 * working then" — the same class of silent falsehood as a flat-zero
 * P50 ghost, which is what this whole workstream is removing.
 *
 * Renders nothing when `truncated` is false or undefined, so presets
 * can drop it in unconditionally.
 */

import { AlertTriangle } from "lucide-react";

import { cn } from "@/lib/utils";

export interface TruncationNoticeProps {
  /** `AggResponse.truncated`; `undefined` from a backend without it. */
  truncated?: boolean;
  className?: string;
}

export function TruncationNotice({ truncated, className }: TruncationNoticeProps) {
  if (!truncated) return null;
  return (
    <p
      role="status"
      className={cn(
        "flex items-start gap-2 rounded-xl border border-dashed px-3 py-2",
        "text-xs text-muted-foreground [text-wrap:pretty]",
        className,
      )}
    >
      <AlertTriangle aria-hidden className="mt-px size-3.5 shrink-0" />
      <span>
        Too many rows for one response — the oldest buckets were dropped, so
        this chart starts later than the selected window. Narrow the window, or
        pick a single repo or user, for a complete series.
      </span>
    </p>
  );
}
