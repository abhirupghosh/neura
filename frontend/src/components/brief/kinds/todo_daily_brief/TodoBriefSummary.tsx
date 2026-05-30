"use client";

import { AlarmClock, CheckCircle2, Sparkles } from "lucide-react";

import type { TodoBriefSummaryBlock } from "@/types/automations";

import { registerBlock } from "../../registry";

/**
 * Hero card at the top of a TodoDailyBrief. Carries the agent's headline
 * ("3 open to-dos, 1 overdue") plus the deterministic count row. The counts
 * come from the backend as structured fields, so the headline string is
 * never parsed — it is display-only.
 */
export function TodoBriefSummary({ block }: { block: TodoBriefSummaryBlock }) {
  return (
    <article
      data-testid="todo-brief-summary"
      className="rounded-xl border bg-card p-5 shadow-sm"
    >
      {/* Rule 10: headline is balanced (h2 inherits text-balance from base) so a
          two-line "3 open, 1 overdue" doesn't leave an orphan word. */}
      <h2 className="text-lg font-semibold leading-tight text-foreground">
        {block.headline}
      </h2>
      <p className="feel-tabular mt-1 text-xs text-muted-foreground">
        Captured window: last {block.window_hours}h
      </p>
      <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-sm text-foreground">
        <Stat
          icon={<CheckCircle2 className="h-4 w-4" aria-hidden />}
          label="Open"
        >
          {block.open_count}
        </Stat>
        <Stat
          icon={<AlarmClock className="h-4 w-4" aria-hidden />}
          label="Overdue"
        >
          {block.overdue_count}
        </Stat>
        <Stat icon={<Sparkles className="h-4 w-4" aria-hidden />} label="New">
          {block.captured_today_count}
        </Stat>
      </dl>
    </article>
  );
}

function Stat({
  icon,
  label,
  children,
}: {
  icon: React.ReactNode;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-muted-foreground">{icon}</span>
      <dt className="sr-only">{label}</dt>
      <dd className="font-medium tabular-nums">{children}</dd>
      <span className="text-xs text-muted-foreground">{label.toLowerCase()}</span>
    </div>
  );
}

registerBlock<TodoBriefSummaryBlock>(
  "todo_daily_brief",
  1,
  "todo_daily_brief.summary",
  TodoBriefSummary
);
