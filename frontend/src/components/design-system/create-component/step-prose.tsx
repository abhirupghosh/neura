"use client";

/**
 * Step 2 — Prose. Four required textareas matching the NOT NULL prose
 * columns on ``components``. Each label has a helper line that
 * explains what the field is supposed to capture — these prompts
 * shape what designers + AI agents subsequently read.
 */

import { Info } from "lucide-react";

import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

import type { WizardState } from "./wizard-state";

interface StepProseProps {
  state: WizardState;
  onChange: (patch: Partial<WizardState>) => void;
}

interface ProseField {
  key: "when_used" | "how_behaves" | "interactions" | "information";
  label: string;
  helper: string;
  placeholder: string;
}

const FIELDS: ProseField[] = [
  {
    key: "when_used",
    label: "When used",
    helper: "When should a designer reach for this block?",
    placeholder: "Reach for this when…",
  },
  {
    key: "how_behaves",
    label: "How it behaves",
    helper: "Visual + state behavior (hover / focus / loading / empty).",
    placeholder: "Default state is …; on hover the …; on press …",
  },
  {
    key: "interactions",
    label: "Interactions",
    helper: "Keyboard, ARIA, touch targets.",
    placeholder: "Keyboard: …; ARIA role …; touch target ≥ 36px.",
  },
  {
    key: "information",
    label: "Information",
    helper: "What data the component accepts or displays.",
    placeholder: "Accepts label, variant, onClick. Renders the label inside …",
  },
];

export function StepProse({ state, onChange }: StepProseProps) {
  return (
    <div className="flex flex-col gap-5" data-testid="step-prose">
      {FIELDS.map((f) => {
        const value = state[f.key];
        const empty = value.trim().length === 0;
        return (
          <label
            key={f.key}
            className="flex flex-col gap-1.5"
            data-testid={`step-prose-${f.key}`}
          >
            <span className="flex items-center justify-between gap-2 text-[11px] uppercase tracking-wider text-muted-foreground">
              <span>
                {f.label} <span className="text-destructive">*</span>
              </span>
              <span
                className="inline-flex items-center gap-1 text-[10px] normal-case tracking-normal text-muted-foreground/80"
                title={f.helper}
                data-testid={`step-prose-${f.key}-tooltip`}
              >
                <Info className="h-3 w-3" />
                {f.helper}
              </span>
            </span>
            <Textarea
              value={value}
              onChange={(e) => onChange({ [f.key]: e.target.value })}
              placeholder={f.placeholder}
              className={cn(
                "min-h-[80px] text-sm",
                empty && "border-destructive/40",
              )}
              data-testid={`step-prose-${f.key}-input`}
            />
          </label>
        );
      })}
    </div>
  );
}
