/**
 * The digest's judgement of how a session family ended (telemetry migration
 * 025): `shipped | partial | abandoned | exploratory | unknown`.
 *
 * Kept apart from the row's stream outcome pill (`active`, `stuck`, …): that
 * one is a fact from the event stream, this one a model's reading of the
 * conversation, and the label says "digest" wherever the two could meet.
 */

import { Badge } from "@/components/ui/badge";
import type { TelemetryDigestOutcome } from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

export const DIGEST_OUTCOME_LABEL: Record<TelemetryDigestOutcome, string> = {
  shipped: "Shipped",
  partial: "Partial",
  abandoned: "Abandoned",
  exploratory: "Exploratory",
  unknown: "Outcome unknown",
};

const DIGEST_OUTCOME_CLASS: Record<TelemetryDigestOutcome, string> = {
  shipped: "border-surface-success-border bg-surface-success text-surface-success-foreground",
  partial: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  abandoned: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  exploratory: "border-border bg-muted text-muted-foreground",
  unknown: "border-border bg-muted text-muted-foreground",
};

function known(outcome: string): outcome is TelemetryDigestOutcome {
  // Own keys only: `in` would accept "toString" and friends off the prototype.
  return Object.prototype.hasOwnProperty.call(DIGEST_OUTCOME_LABEL, outcome);
}

export function DigestOutcomeBadge({ outcome }: { outcome: string }) {
  const key: TelemetryDigestOutcome = known(outcome) ? outcome : "unknown";
  return (
    <Badge
      variant="outline"
      className={cn("shrink-0 text-[10px]", DIGEST_OUTCOME_CLASS[key])}
      title="How the session family ended, as its digest reads it"
      data-testid="digest-outcome"
    >
      {DIGEST_OUTCOME_LABEL[key]}
    </Badge>
  );
}
