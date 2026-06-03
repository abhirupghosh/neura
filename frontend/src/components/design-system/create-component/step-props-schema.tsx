"use client";

/**
 * Step 3 — Props schema (optional).
 *
 * Wraps ``PropsSchemaBuilder`` and shows a live JSON preview of the
 * serialized ``props_schema`` + ``default_props`` to the right. The
 * "Skip" button clears the rows and stamps ``propsSkipped`` so the
 * review step can show the right summary.
 */

import { useMemo } from "react";

import { Button } from "@/components/ui/button";

import { PropsSchemaBuilder } from "./props-schema-builder";
import { rowsToPayload, makeEmptyRow } from "./props-schema-helpers";
import type { WizardState } from "./wizard-state";

interface StepPropsSchemaProps {
  state: WizardState;
  onChange: (patch: Partial<WizardState>) => void;
}

export function StepPropsSchema({ state, onChange }: StepPropsSchemaProps) {
  const payload = useMemo(
    () => rowsToPayload(state.propRows),
    [state.propRows],
  );

  // Show an empty starter row the first time the user lands on the
  // step if they haven't either skipped or added anything yet. Pure
  // ergonomic touch — the user can still hit "Skip" to bail.
  const rowsToShow =
    state.propRows.length === 0 && !state.propsSkipped
      ? [makeEmptyRow()]
      : state.propRows;

  return (
    <div
      className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_320px]"
      data-testid="step-props-schema"
    >
      <div className="flex min-w-0 flex-col gap-3">
        <div className="flex items-center justify-between">
          <p className="text-xs text-muted-foreground">
            Declare each prop the component should accept. Optional; skip to
            create a no-prop component.
          </p>
          <Button
            type="button"
            variant={state.propsSkipped ? "default" : "ghost"}
            size="sm"
            onClick={() =>
              onChange({
                propRows: [],
                propsSkipped: !state.propsSkipped,
              })
            }
            data-testid="step-props-skip"
          >
            {state.propsSkipped ? "Add props instead" : "Skip props"}
          </Button>
        </div>

        {!state.propsSkipped ? (
          <PropsSchemaBuilder
            rows={rowsToShow}
            onChange={(rows) => onChange({ propRows: rows })}
          />
        ) : (
          <div
            className="rounded-md border border-dashed bg-muted/30 px-4 py-6 text-center text-xs text-muted-foreground"
            data-testid="step-props-skipped-banner"
          >
            Props skipped. ``props_schema`` and ``default_props`` will be
            empty objects on the created component.
          </div>
        )}
      </div>

      <aside
        className="flex min-w-0 flex-col gap-3 rounded-md border bg-card/50 p-3"
        data-testid="step-props-preview"
      >
        <div>
          <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
            props_schema
          </p>
          <pre
            className="mt-1 overflow-x-auto rounded-md bg-muted/40 p-2 font-mono text-[11px] leading-snug"
            data-testid="step-props-preview-schema"
          >
            {JSON.stringify(payload.props_schema, null, 2)}
          </pre>
        </div>
        <div>
          <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
            default_props
          </p>
          <pre
            className="mt-1 overflow-x-auto rounded-md bg-muted/40 p-2 font-mono text-[11px] leading-snug"
            data-testid="step-props-preview-defaults"
          >
            {JSON.stringify(payload.default_props, null, 2)}
          </pre>
        </div>
      </aside>
    </div>
  );
}
