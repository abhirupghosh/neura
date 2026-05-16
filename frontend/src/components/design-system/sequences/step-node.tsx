"use client";

import { Component, FileText, Frame, GitBranch, Layers, Square, Zap } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { BlockKind, SequenceStep } from "@/lib/design-system/types";

import { BRANCH_LABEL_CLASSES, SIGNAL_META } from "./constants";

interface StepNodeProps {
  step: SequenceStep;
  /** 1-based numbering for the visible step label. */
  index: number;
  /** True when this step is the active selection in the drawer. */
  selected?: boolean;
  onSelect?: (step: SequenceStep) => void;
}

const ON_KIND_ICONS: Record<BlockKind, React.ComponentType<{ className?: string }>> = {
  flow: GitBranch,
  page: FileText,
  screen: Frame,
  section: Layers,
  component: Component,
  token: Square,
  animation: Square,
  sequence: GitBranch,
};

/**
 * Single node card inside the journey tree. Renders the step number, the
 * action it performs (id today — looking up name in a follow-up), the block
 * context (kind + truncated id), and any emitted learning signal.
 *
 * Clicking the card calls `onSelect(step)` so the parent can open the drawer.
 * Selected nodes get a primary ring so the user can tell at a glance which
 * step the drawer is describing.
 */
export function StepNode({ step, index, selected, onSelect }: StepNodeProps) {
  const Icon = ON_KIND_ICONS[step.on_kind] ?? Layers;
  const signal = step.emits_signal ? SIGNAL_META[step.emits_signal] : null;
  const shortId = step.on_id.slice(0, 8);
  const actionLabel = step.action_id ? step.action_id.replace(/^act-/, "") : "—";

  return (
    <button
      type="button"
      onClick={() => onSelect?.(step)}
      data-testid={`step-node-${step.id}`}
      data-step-id={step.id}
      // scroll-snap-align lets the parent timeline scroll container snap
      // each step to the start of the viewport on touch swipes.
      style={{ scrollSnapAlign: "start" }}
      className={cn(
        "group relative flex w-[260px] flex-col gap-2 rounded-lg border bg-card p-3 text-left shadow-sm transition-all",
        "hover:border-primary/40 hover:shadow-md",
        selected
          ? "border-primary ring-2 ring-primary/40"
          : "border-border",
        signal && !selected ? signal.ringColor + " ring-1" : "",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-muted text-[10px] font-semibold text-foreground">
            {index}
          </span>
          step
        </div>
        {step.branch_label ? (
          <Badge
            variant="outline"
            className={cn(
              "h-5 px-1.5 text-[9px] font-medium uppercase tracking-wider",
              BRANCH_LABEL_CLASSES[step.branch_label] ?? "",
            )}
          >
            {step.branch_label}
          </Badge>
        ) : (
          <Badge
            variant="outline"
            className="h-5 px-1.5 text-[9px] font-medium uppercase tracking-wider"
          >
            primary
          </Badge>
        )}
      </div>

      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-1.5 text-sm font-medium">
          <Icon className="h-3.5 w-3.5 shrink-0 text-primary" />
          <span className="truncate">{actionLabel}</span>
        </div>
        <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
          <span className="font-mono">{step.on_kind}</span>
          <span>·</span>
          <code className="truncate font-mono">{shortId}…</code>
        </div>
      </div>

      {signal ? (
        <span
          data-testid={`step-signal-${step.id}`}
          className={cn(
            "inline-flex w-fit items-center gap-1 rounded-full border px-1.5 py-0.5 text-[9px] font-medium",
            signal.color,
          )}
          title={signal.description}
        >
          <Zap className="h-2.5 w-2.5" aria-hidden />
          {signal.label}
        </span>
      ) : null}
    </button>
  );
}
