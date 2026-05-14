"use client";

import { Info } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { getFieldDocs } from "@/lib/design-system/schema-docs";
import type { SequenceStep } from "@/lib/design-system/types";

import { BRANCH_LABEL_CLASSES, SIGNAL_META } from "./constants";

interface StepDrawerProps {
  step: SequenceStep | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * Right-side sheet that surfaces *every* column of a `sequence_steps` row.
 * Each labelled field carries an info tooltip wired up to the schema-docs
 * JSON, so a designer hovering on `branch_condition` sees the canonical
 * description without leaving the page.
 */
export function StepDrawer({ step, open, onOpenChange }: StepDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="w-full sm:max-w-md"
        data-testid="step-drawer"
      >
        {step ? (
          <>
            <SheetHeader>
              <SheetTitle className="flex items-center gap-2">
                Step #{step.position}
                {step.branch_label ? (
                  <Badge
                    variant="outline"
                    className={cn(
                      "h-5 px-1.5 text-[10px] uppercase tracking-wider",
                      BRANCH_LABEL_CLASSES[step.branch_label] ?? "",
                    )}
                  >
                    {step.branch_label}
                  </Badge>
                ) : (
                  <Badge
                    variant="outline"
                    className="h-5 px-1.5 text-[10px] uppercase tracking-wider"
                  >
                    primary
                  </Badge>
                )}
              </SheetTitle>
              <SheetDescription>
                Full row from{" "}
                <code className="font-mono">sequence_steps</code>.
              </SheetDescription>
            </SheetHeader>

            <TooltipProvider delayDuration={150}>
              <div className="flex flex-col gap-4 overflow-y-auto px-4 pb-6">
                <Field label="action_id" value={step.action_id ?? "—"} mono={!!step.action_id} />
                <Field label="on_kind" value={step.on_kind} />
                <Field label="on_id" value={step.on_id} mono />
                <Field
                  label="parent_step_id"
                  value={step.parent_step_id ?? "— (root)"}
                  mono={!!step.parent_step_id}
                />
                <Field label="branch_label" value={step.branch_label ?? "— (primary)"} />
                <Field label="position" value={String(step.position)} />
                <Field
                  label="precondition_state_id"
                  value={step.precondition_state_id ?? "—"}
                  mono={!!step.precondition_state_id}
                />
                <Field
                  label="postcondition_state_id"
                  value={step.postcondition_state_id ?? "—"}
                  mono={!!step.postcondition_state_id}
                />

                {step.branch_condition ? (
                  <FieldBlock label="branch_condition">
                    <pre className="overflow-x-auto rounded-md bg-muted/40 p-2 text-[11px]">
                      {JSON.stringify(step.branch_condition, null, 2)}
                    </pre>
                  </FieldBlock>
                ) : null}

                {step.emits_signal ? (
                  <FieldBlock label="emits_signal">
                    <span
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium",
                        SIGNAL_META[step.emits_signal].color,
                      )}
                    >
                      {SIGNAL_META[step.emits_signal].label}
                    </span>
                    <p className="mt-1 text-[11px] text-muted-foreground">
                      {SIGNAL_META[step.emits_signal].description}
                    </p>
                  </FieldBlock>
                ) : null}

                {step.input_example ? (
                  <FieldBlock label="input_example">
                    <pre className="overflow-x-auto rounded-md bg-muted/40 p-2 text-[11px]">
                      {JSON.stringify(step.input_example, null, 2)}
                    </pre>
                  </FieldBlock>
                ) : null}

                {step.notes ? (
                  <FieldBlock label="notes">
                    <p className="text-sm leading-relaxed text-foreground/90">
                      {step.notes}
                    </p>
                  </FieldBlock>
                ) : null}
              </div>
            </TooltipProvider>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

function FieldLabel({ name }: { name: string }) {
  const docs = getFieldDocs("sequence_steps", name);
  return (
    <div className="flex items-center gap-1 text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
      <code className="font-mono">{name}</code>
      {docs?.description ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-label={`Schema doc for ${name}`}
              className="text-muted-foreground/60 hover:text-foreground"
            >
              <Info className="h-3 w-3" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="left" className="max-w-xs text-xs">
            {docs.description.replace(/[*_`]/g, "")}
          </TooltipContent>
        </Tooltip>
      ) : null}
    </div>
  );
}

function Field({
  label,
  value,
  mono,
}: {
  label: string;
  value: string;
  mono?: boolean;
}) {
  return (
    <div className="flex flex-col gap-0.5">
      <FieldLabel name={label} />
      <span
        className={cn(
          "text-sm text-foreground/90",
          mono ? "break-all font-mono text-xs" : "",
        )}
      >
        {value}
      </span>
    </div>
  );
}

function FieldBlock({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1">
      <FieldLabel name={label} />
      {children}
    </div>
  );
}
