"use client";

import { Badge } from "@/components/ui/badge";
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
  if (status === "running" || status === "waiting") {
    return (
      <Badge variant="surface-info">
        <span className="text-2xs">{status}</span>
      </Badge>
    );
  }
  if (status === "completed" || status === "released" || status === "pushed") {
    return (
      <Badge variant="surface-success">
        <span className="text-2xs">{status}</span>
      </Badge>
    );
  }
  if (status === "failed" || status === "error") {
    return (
      <Badge variant="surface-error">
        <span className="text-2xs">{status}</span>
      </Badge>
    );
  }
  return (
    <Badge variant="outline">
      <span className="text-2xs text-muted-foreground">{status}</span>
    </Badge>
  );
}
