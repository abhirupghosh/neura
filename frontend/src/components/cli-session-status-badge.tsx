"use client";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { CLISessionStatus } from "@/lib/types";

const STATUS_STYLES: Record<CLISessionStatus, string> = {
  initializing: "bg-gray-500/10 text-gray-500 border-gray-500/20",
  running: "bg-blue-500/10 text-blue-500 border-blue-500/20",
  waiting: "bg-amber-500/10 text-amber-500 border-amber-500/20",
  completed: "bg-green-500/10 text-green-500 border-green-500/20",
  error: "bg-red-500/10 text-red-500 border-red-500/20",
  stopped: "bg-orange-500/10 text-orange-500 border-orange-500/20",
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
