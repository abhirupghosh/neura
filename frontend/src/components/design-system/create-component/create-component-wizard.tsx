"use client";

/**
 * Top-level orchestrator for the create-component wizard (Phase 14).
 *
 * Owns the wizard ``state``, renders the step progress indicator at
 * the top, switches between step bodies, and exposes back/next
 * navigation gated by ``isStepValid``. On success it closes the
 * dialog, surfaces a toast through the inspector toast provider (or
 * a console fallback when the wizard is mounted outside one), and
 * navigates to the new component's inspector deep link.
 */

import { useCallback, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useSWRConfig } from "swr";
import { ArrowLeft, ArrowRight, Check } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useInspectorToast } from "@/components/design-system/inspector/toast";
import type { DSComponent } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

import { StepCode } from "./step-code";
import { StepIdentity } from "./step-identity";
import { StepProse } from "./step-prose";
import { StepPropsSchema } from "./step-props-schema";
import { StepReview } from "./step-review";
import {
  isStepValid,
  makeInitialState,
  STEP_TITLES,
  type WizardState,
} from "./wizard-state";

interface CreateComponentWizardProps {
  open: boolean;
  onOpenChange: (next: boolean) => void;
  /**
   * Override the post-create navigation target. Defaults to the
   * Inspector deep link. Tests pass an in-process spy.
   */
  onCreated?: (component: DSComponent) => void;
}

/**
 * Public wizard entry. Owns nothing but the open state — the rest
 * lives in the inner ``WizardBody`` so a parent open ↔ close cycle
 * remounts the body via ``key`` and we never need a ``useEffect``
 * to bulk-reset state.
 */
export function CreateComponentWizard({
  open,
  onOpenChange,
  onCreated,
}: CreateComponentWizardProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        // Phase 14: Wizard needs more horizontal real estate than the default
        // ``sm:max-w-lg`` Radix dialog. Cap at 920px on tablet+ so the props
        // builder columns don't get cramped.
        //
        // Phase 17 / NEURA-530: on phone (<sm) the inherited
        // ``max-w-[calc(100%-2rem)]`` from Dialog already keeps the modal
        // off the edges. We add ``max-h-[90vh] overflow-y-auto`` so the
        // step body + footer stay reachable when the on-screen keyboard
        // shrinks the viewport, and ``p-4 sm:p-6`` so the modal doesn't
        // burn 24px of horizontal padding on a 343px iPhone SE.
        className="max-h-[90vh] overflow-y-auto p-4 sm:max-w-[920px] sm:p-6"
        data-testid="create-component-wizard"
      >
        {/* Keyed on ``open`` so each open mounts a fresh body — no
            ``useEffect`` needed to reset state. Closed body unmounts
            so we don't keep stale timers (slug probe debounce) alive. */}
        {open ? (
          <WizardBody
            key={open ? "open" : "closed"}
            onOpenChange={onOpenChange}
            onCreated={onCreated}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

interface WizardBodyProps {
  onOpenChange: (next: boolean) => void;
  onCreated?: (component: DSComponent) => void;
}

function WizardBody({ onOpenChange, onCreated }: WizardBodyProps) {
  const router = useRouter();
  const { mutate } = useSWRConfig();
  const { showToast } = useInspectorToast();

  const [state, setState] = useState<WizardState>(() => makeInitialState());
  const [step, setStep] = useState(0);

  const patch = useCallback(
    (next: Partial<WizardState>) => setState((prev) => ({ ...prev, ...next })),
    [],
  );

  const stepValid = useMemo(() => isStepValid(state, step), [state, step]);
  const reviewValid = useMemo(() => isStepValid(state, 4), [state]);

  const goBack = useCallback(() => {
    setStep((s) => Math.max(0, s - 1));
  }, []);
  const goNext = useCallback(() => {
    setStep((s) => Math.min(STEP_TITLES.length - 1, s + 1));
  }, []);

  const handleCreated = useCallback(
    (component: DSComponent) => {
      // Invalidate the catalog/list caches so the new component
      // appears immediately when the user returns.
      void mutate(
        (key) => typeof key === "string" && key.startsWith("/components"),
      );
      showToast(`Component "${component.name}" created`, "success");
      onOpenChange(false);
      if (onCreated) {
        onCreated(component);
      } else {
        router.push(`/design-system/inspector/${component.slug}`);
      }
    },
    [mutate, onCreated, onOpenChange, router, showToast],
  );

  return (
    <>
      <DialogHeader>
          <DialogTitle>Create component</DialogTitle>
          <DialogDescription>
            Stamp a new ``draft`` component. You can refine props, code, and
            prototypes from the inspector after submit.
          </DialogDescription>
        </DialogHeader>

        {/* Progress indicator — circles with active + completed states. */}
        <ol
          className="flex items-center gap-2 pt-1"
          data-testid="create-component-progress"
        >
          {STEP_TITLES.map((title, i) => {
            const completed = i < step;
            const current = i === step;
            return (
              <li
                key={title}
                className="flex flex-1 items-center gap-2"
                data-testid={`create-component-progress-step-${i}`}
                data-state={current ? "current" : completed ? "completed" : "pending"}
              >
                <span
                  className={cn(
                    "flex size-6 items-center justify-center rounded-full border text-[11px] font-medium",
                    current && "border-primary bg-primary text-primary-foreground",
                    completed &&
                      "border-surface-success-border bg-surface-success text-surface-success-foreground",
                    !current && !completed && "border-muted-foreground/30 text-muted-foreground",
                  )}
                >
                  {completed ? <Check className="size-3" /> : i + 1}
                </span>
                {/* Phase 17 / NEURA-530: hide the step label on phone so 5
                    titles + 4 connector lines fit in a 343px viewport. The
                    circle + connector remain visible as a compact progress
                    rail. Active step's label still shows so users always
                    know where they are. */}
                <span
                  className={cn(
                    "text-xs",
                    current
                      ? "font-medium text-foreground"
                      : "hidden text-muted-foreground sm:inline",
                  )}
                >
                  {title}
                </span>
                {i < STEP_TITLES.length - 1 ? (
                  <span
                    className={cn(
                      "h-px flex-1 bg-muted-foreground/20",
                      (completed || current) && "bg-primary/40",
                    )}
                    aria-hidden
                  />
                ) : null}
              </li>
            );
          })}
        </ol>

        {/* Step body */}
        <div className="max-h-[60vh] min-h-[280px] overflow-y-auto py-2">
          {step === 0 ? <StepIdentity state={state} onChange={patch} /> : null}
          {step === 1 ? <StepProse state={state} onChange={patch} /> : null}
          {step === 2 ? <StepPropsSchema state={state} onChange={patch} /> : null}
          {step === 3 ? <StepCode state={state} onChange={patch} /> : null}
          {step === 4 ? (
            <StepReview state={state} onCreated={handleCreated} />
          ) : null}
        </div>

        {/* Footer nav — Review step renders its own submit, so the
            shell only shows Back + Next for steps 0–3, and Back +
            "Can't submit" hint when invalid on the review step. */}
        <div className="flex items-center justify-between gap-2 border-t pt-3">
          {/* Phase 17 / NEURA-530: ``min-h-11`` on phone so Back/Next clear
              the iOS tap floor. ``size="sm"`` keeps the desktop chrome
              compact via the ``sm:h-8`` reset. */}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={goBack}
            disabled={step === 0}
            data-testid="create-component-back"
            className="min-h-11 sm:min-h-0"
          >
            <ArrowLeft className="mr-1.5 size-3.5" />
            Back
          </Button>

          {step < STEP_TITLES.length - 1 ? (
            <Button
              type="button"
              size="sm"
              onClick={goNext}
              disabled={!stepValid}
              data-testid="create-component-next"
              className="min-h-11 sm:min-h-0"
            >
              Next
              <ArrowRight className="ml-1.5 size-3.5" />
            </Button>
          ) : (
            <span
              className={cn(
                "text-[11px]",
                reviewValid ? "text-muted-foreground" : "text-destructive",
              )}
              data-testid="create-component-review-status"
            >
              {reviewValid
                ? "Ready to create — hit the button above."
                : "Some required fields are missing. Step back and fill them in."}
            </span>
          )}
        </div>
    </>
  );
}
