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

export const DIGEST_OUTCOME_LABEL: Record<TelemetryDigestOutcome, string> = {
  shipped: "Shipped",
  partial: "Partial",
  abandoned: "Abandoned",
  exploratory: "Exploratory",
  unknown: "Outcome unknown",
};

function known(outcome: string): outcome is TelemetryDigestOutcome {
  // Own keys only: `in` would accept "toString" and friends off the prototype.
  return Object.prototype.hasOwnProperty.call(DIGEST_OUTCOME_LABEL, outcome);
}

export function DigestOutcomeBadge({ outcome }: { outcome: string }) {
  const key: TelemetryDigestOutcome = known(outcome) ? outcome : "unknown";
  const variant =
    key === "shipped"
      ? "surface-success"
      : key === "partial"
        ? "surface-info"
        : key === "abandoned"
          ? "surface-warning"
          : "outline";
  return (
    <Badge
      variant={variant}
      className="shrink-0"
      title="How the session family ended, as its digest reads it"
      data-testid="digest-outcome"
    >
      <span className={variant === "outline" ? "text-3xs text-muted-foreground" : "text-3xs"}>
        {DIGEST_OUTCOME_LABEL[key]}
      </span>
    </Badge>
  );
}
