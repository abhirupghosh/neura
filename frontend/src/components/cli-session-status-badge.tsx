"use client";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { CLISessionStatus } from "@/lib/types";

const STATUS_STYLES: Record<CLISessionStatus, string> = {
  initializing: "bg-muted text-muted-foreground border-border",
  running: "bg-surface-info text-surface-info-foreground border-surface-info-border",
  waiting: "bg-surface-warning text-surface-warning-foreground border-surface-warning-border",
  completed: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  error: "bg-surface-error text-surface-error-foreground border-surface-error-border",
  stopped: "bg-surface-warning text-surface-warning-foreground border-surface-warning-border",
};

interface CLISessionStatusBadgeProps {
  status: CLISessionStatus;
  className?: string;
}

export function CLISessionStatusBadge({ status, className }: CLISessionStatusBadgeProps) {
  return (
    <Badge variant="outline" className={cn("text-xs", STATUS_STYLES[status], className)}>
      {status}
    </Badge>
  );
}
