"use client";

const PRIORITY_CONFIG: Record<
  number,
  { label: string; color: string; icon: string }
> = {
  0: { label: "No priority", color: "text-muted-foreground", icon: "---" },
  1: { label: "Urgent", color: "text-surface-error-foreground", icon: "!!!" },
  2: { label: "High", color: "text-surface-warning-foreground", icon: "!!" },
  3: { label: "Medium", color: "text-surface-warning-foreground", icon: "!" },
  4: { label: "Low", color: "text-surface-info-foreground", icon: "..." },
};

export function IssuePriorityIcon({ priority }: { priority: number }) {
  const config = PRIORITY_CONFIG[priority] || PRIORITY_CONFIG[0];

  return (
    <span className={`text-xs font-mono ${config.color}`} title={config.label}>
      {config.icon}
    </span>
  );
}
