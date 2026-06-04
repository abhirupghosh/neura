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
      ? "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300"
      : status === "completed" || status === "released" || status === "pushed"
        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
        : status === "failed" || status === "error"
          ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
          : "border-muted-foreground/30 text-muted-foreground";
  return (
    <Badge variant="outline" className={cn("text-[11px]", tone)}>
      {status}
    </Badge>
  );
}
