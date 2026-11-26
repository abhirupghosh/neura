"use client";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { DatabaseFieldDefinition } from "@/lib/api/database-views";

import { formatFieldValue } from "./format";

/** Renders a single field value: enum/status badges, else a formatted string. */
export function CellValue({
  field,
  value,
}: {
  field: DatabaseFieldDefinition;
  value: unknown;
}) {
  if (field.slug === "resource" && typeof value === "string") {
    return <Badge variant="outline">{value}</Badge>;
  }
  if (field.slug === "status" && typeof value === "string") {
    return <StatusBadge status={value} />;
  }
  return <span>{formatFieldValue(field, value)}</span>;
}

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "running" || status === "waiting"
      ? "border-surface-info-border bg-surface-info text-surface-info-foreground"
      : status === "completed" || status === "released" || status === "pushed"
        ? "border-surface-success-border bg-surface-success text-surface-success-foreground"
        : status === "failed" || status === "error"
          ? "border-surface-error-border bg-surface-error text-surface-error-foreground"
          : "border-muted-foreground/30 text-muted-foreground";
  return (
    <Badge variant="outline" className={cn("text-[11px]", tone)}>
      {status}
    </Badge>
  );
}
