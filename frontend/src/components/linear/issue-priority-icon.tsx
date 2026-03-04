"use client";

const PRIORITY_CONFIG: Record<
  number,
  { label: string; color: string; icon: string }
> = {
  0: { label: "No priority", color: "text-gray-400", icon: "---" },
  1: { label: "Urgent", color: "text-red-600", icon: "!!!" },
  2: { label: "High", color: "text-orange-500", icon: "!!" },
  3: { label: "Medium", color: "text-yellow-500", icon: "!" },
  4: { label: "Low", color: "text-blue-400", icon: "..." },
};

export function IssuePriorityIcon({ priority }: { priority: number }) {
  const config = PRIORITY_CONFIG[priority] || PRIORITY_CONFIG[0];

  return (
    <span className={`text-xs font-mono ${config.color}`} title={config.label}>
      {config.icon}
    </span>
  );
}
