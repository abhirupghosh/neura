"use client";

import { useMemo } from "react";

import { cn } from "@/lib/utils";
import type { SequenceStep } from "@/lib/design-system/types";

import { StepNode } from "./step-node";

interface JourneyTimelineProps {
  steps: SequenceStep[];
  selectedStepId?: string | null;
  onSelectStep?: (step: SequenceStep) => void;
}

interface StepNodeData {
  step: SequenceStep;
  /** Visual 1-based numbering (pre-order traversal). */
  index: number;
  children: StepNodeData[];
}

/**
 * Build a tree of steps using `parent_step_id`. Root nodes have a null
 * parent. Siblings under the same parent are ordered by `position` to
 * respect the schema's sibling ordering constraint.
 *
 * Defensive: if we encounter an orphan step (parent_step_id points at
 * a non-existent id), we promote it to a root so the tree still renders.
 */
function buildTree(steps: SequenceStep[]): StepNodeData[] {
  const byId = new Map<string, StepNodeData>();
  const roots: StepNodeData[] = [];

  // First pass: wrap each step.
  steps.forEach((s) => {
    byId.set(s.id, { step: s, index: 0, children: [] });
  });

  // Second pass: link.
  steps.forEach((s) => {
    const node = byId.get(s.id);
    if (!node) return;
    if (s.parent_step_id && byId.has(s.parent_step_id)) {
      const parent = byId.get(s.parent_step_id);
      parent?.children.push(node);
    } else {
      roots.push(node);
    }
  });

  // Third pass: sort siblings by position.
  const sortKids = (n: StepNodeData) => {
    n.children.sort((a, b) => a.step.position - b.step.position);
    n.children.forEach(sortKids);
  };
  roots.sort((a, b) => a.step.position - b.step.position);
  roots.forEach(sortKids);

  // Fourth pass: assign pre-order numbering for visible labels.
  let counter = 1;
  const number = (n: StepNodeData) => {
    n.index = counter++;
    n.children.forEach(number);
  };
  roots.forEach(number);

  return roots;
}

interface BranchProps {
  node: StepNodeData;
  selectedStepId?: string | null;
  onSelectStep?: (step: SequenceStep) => void;
  /** True when this node is the first child of its parent — used to subtly
   *  reduce padding above so connector lines land flush. */
  isFirstChild?: boolean;
}

/**
 * Recursive renderer. Each node renders the step card, then below it a
 * horizontal row of child branches separated by a connector line on the
 * left of each child. The fan-out is intentionally vertical-with-horizontal
 * children — it reads well in narrow viewports and screenshots cleanly.
 */
function Branch({ node, selectedStepId, onSelectStep, isFirstChild = false }: BranchProps) {
  const { step, children, index } = node;
  const hasChildren = children.length > 0;
  const isFanOut = children.length > 1;

  return (
    <div
      className={cn(
        "relative flex flex-col items-center",
        isFirstChild ? "pt-0" : "pt-2",
      )}
    >
      {/* connector from parent (drawn by parent via ::before only when this is a child) */}
      <StepNode
        step={step}
        index={index}
        selected={selectedStepId === step.id}
        onSelect={onSelectStep}
      />

      {hasChildren ? (
        <>
          {/* vertical drop line into the children row */}
          <div
            aria-hidden
            className="my-2 h-6 w-px bg-border"
            data-testid={`tree-trunk-${step.id}`}
          />
          {isFanOut ? (
            // Multiple children: render a horizontal row with a top-edge
            // bus that joins all child columns.
            <div className="relative flex flex-col items-stretch">
              {/* horizontal bus connecting all children */}
              <div
                aria-hidden
                className="absolute left-0 right-0 top-0 h-px bg-border"
              />
              <div className="flex items-start gap-6 pt-3">
                {children.map((child) => (
                  <ChildColumn
                    key={child.step.id}
                    node={child}
                    selectedStepId={selectedStepId}
                    onSelectStep={onSelectStep}
                  />
                ))}
              </div>
            </div>
          ) : (
            // Single child: just nest it directly underneath.
            <div className="flex flex-col items-center">
              {children.map((child) => (
                <Branch
                  key={child.step.id}
                  node={child}
                  selectedStepId={selectedStepId}
                  onSelectStep={onSelectStep}
                  isFirstChild
                />
              ))}
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}

/**
 * One column inside a fan-out row. The column carries a small vertical
 * connector tab at the top (joining the horizontal bus drawn by the parent
 * Branch) and then renders its own subtree.
 */
function ChildColumn({
  node,
  selectedStepId,
  onSelectStep,
}: {
  node: StepNodeData;
  selectedStepId?: string | null;
  onSelectStep?: (step: SequenceStep) => void;
}) {
  return (
    <div className="relative flex flex-col items-center">
      {/* short vertical stub from the horizontal bus into the card */}
      <div
        aria-hidden
        className="absolute -top-3 left-1/2 h-3 w-px -translate-x-1/2 bg-border"
        data-testid={`tree-stub-${node.step.id}`}
      />
      <Branch
        node={node}
        selectedStepId={selectedStepId}
        onSelectStep={onSelectStep}
        isFirstChild
      />
    </div>
  );
}

export function JourneyTimeline({
  steps,
  selectedStepId,
  onSelectStep,
}: JourneyTimelineProps) {
  const tree = useMemo(() => buildTree(steps), [steps]);

  if (tree.length === 0) {
    return (
      <div className="flex items-center justify-center rounded-md border border-dashed py-12 text-sm text-muted-foreground">
        This sequence has no steps yet.
      </div>
    );
  }

  return (
    <div
      data-testid="journey-timeline"
      className="overflow-x-auto rounded-lg border bg-gradient-to-b from-muted/20 to-transparent p-8"
      style={{
        // CSS modules-free way to opt the scroll container into mandatory
        // x-axis snap + iOS momentum touch scrolling. Falls back gracefully
        // on browsers without snap (smooth pan, no snap).
        scrollSnapType: "x mandatory",
        WebkitOverflowScrolling: "touch",
      }}
    >
      <div className="flex min-w-fit flex-col items-center gap-4">
        {tree.map((root, i) => (
          <Branch
            key={root.step.id}
            node={root}
            selectedStepId={selectedStepId}
            onSelectStep={onSelectStep}
            isFirstChild={i === 0}
          />
        ))}
      </div>
    </div>
  );
}
