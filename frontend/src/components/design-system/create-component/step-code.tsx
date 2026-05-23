"use client";

/**
 * Step 4 — Initial code (optional).
 *
 * CodeMirror editor pre-filled with a minimal TSX scaffold that reads
 * back the declared props. The user can skip — when they do, the
 * wizard won't issue a PUT to the block-code route after creation.
 */

import { useMemo } from "react";

import { Button } from "@/components/ui/button";

import { CodeMirrorEditor } from "@/components/design-system/inspector/code-editor/code-mirror-editor";
import { rowsToPayload, type PropRowType } from "./props-schema-builder";
import { DEFAULT_CODE, type WizardState } from "./wizard-state";

interface StepCodeProps {
  state: WizardState;
  onChange: (patch: Partial<WizardState>) => void;
}

const TS_TYPE_BY_PROP: Record<PropRowType, string> = {
  string: "string",
  number: "number",
  boolean: "boolean",
  object: "Record<string, unknown>",
  array: "unknown[]",
};

/**
 * Render a TSX scaffold that defines a ``Props`` type derived from
 * the declared props, then spreads them into a placeholder element.
 * Kept deliberately tiny — designers tweak from here.
 */
function buildScaffold(state: WizardState): string {
  const payload = rowsToPayload(state.propRows);
  const propEntries = Object.entries(payload.props_schema);
  if (propEntries.length === 0) {
    return DEFAULT_CODE;
  }
  const propLines = propEntries
    .map(([name, raw]) => {
      const entry = (raw ?? {}) as { type?: PropRowType };
      const tsType = entry.type ? TS_TYPE_BY_PROP[entry.type] : "unknown";
      return `  ${name}?: ${tsType};`;
    })
    .join("\n");
  const componentName =
    state.name
      .split(/[^a-zA-Z0-9]+/)
      .filter(Boolean)
      .map((part) => part[0].toUpperCase() + part.slice(1))
      .join("") || "Component";
  return `import * as React from "react";

type Props = {
${propLines}
};

export default function ${componentName}(props: Props) {
  return <div>{/* implement me */}</div>;
}
`;
}

export function StepCode({ state, onChange }: StepCodeProps) {
  // When the user lands on the step without having edited the code
  // yet (it still equals DEFAULT_CODE), we rebuild the scaffold from
  // the latest props so they don't have to type the Props type by
  // hand. Once they edit anything, we leave it alone.
  const scaffold = useMemo(() => buildScaffold(state), [state]);
  const effectiveCode =
    state.code === DEFAULT_CODE || state.code === ""
      ? scaffold
      : state.code;

  return (
    <div className="flex flex-col gap-3" data-testid="step-code">
      <div className="flex items-center justify-between">
        <p className="text-xs text-muted-foreground">
          Optional — drop in a starting TSX scaffold. We pre-fill from the
          props you declared.
        </p>
        <Button
          type="button"
          variant={state.codeSkipped ? "default" : "ghost"}
          size="sm"
          onClick={() =>
            onChange({
              codeSkipped: !state.codeSkipped,
              // When skipping, blank out the code so the review step
              // doesn't accidentally show the scaffold and PUT it.
              code: state.codeSkipped ? scaffold : "",
            })
          }
          data-testid="step-code-skip"
        >
          {state.codeSkipped ? "Add code instead" : "Skip code"}
        </Button>
      </div>

      {state.codeSkipped ? (
        <div
          className="rounded-md border border-dashed bg-muted/30 px-4 py-6 text-center text-xs text-muted-foreground"
          data-testid="step-code-skipped-banner"
        >
          Code skipped. No ``block_code`` row will be created on submit.
        </div>
      ) : (
        <div className="rounded-md border">
          <CodeMirrorEditor
            value={effectiveCode}
            onChange={(next) => onChange({ code: next })}
            language="react_tsx"
            height="320px"
            data-testid="step-code-editor"
          />
        </div>
      )}
    </div>
  );
}
