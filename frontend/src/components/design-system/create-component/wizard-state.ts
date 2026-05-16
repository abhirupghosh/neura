/**
 * Shared state shape for the create-component wizard (Phase 14).
 *
 * Lives in its own module so the step components can import the type
 * without dragging in the whole wizard tree (keeps tests fast and
 * targeted).
 */

import type { ComponentCategory } from "@/lib/design-system/types";
import type { PropRow } from "./props-schema-builder";

export type SlugAvailability =
  | { state: "idle" }
  | { state: "checking" }
  | { state: "free" }
  | { state: "taken" }
  | { state: "error"; message: string };

export interface WizardState {
  // Step 1 — identity
  name: string;
  slug: string;
  /**
   * True until the user touches the slug input — controls whether
   * name → slug auto-derivation continues to fire on each keystroke.
   */
  slugAuto: boolean;
  category: ComponentCategory;
  slugAvailability: SlugAvailability;

  // Step 2 — prose
  when_used: string;
  how_behaves: string;
  interactions: string;
  information: string;

  // Step 3 — props
  propRows: PropRow[];
  /** True when the user explicitly skipped the props step. */
  propsSkipped: boolean;

  // Step 4 — code
  code: string;
  codeSkipped: boolean;
}

export const DEFAULT_CODE = `import * as React from "react";

type Props = {
  // Props declared in step 3 will be wired in here.
};

export default function Component(props: Props) {
  return <div>{/* implement me */}</div>;
}
`;

export function makeInitialState(): WizardState {
  return {
    name: "",
    slug: "",
    slugAuto: true,
    category: "utility",
    slugAvailability: { state: "idle" },
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    propRows: [],
    propsSkipped: false,
    code: DEFAULT_CODE,
    codeSkipped: false,
  };
}

/**
 * Each step gates ``next``-button enablement on a predicate over the
 * current state. Centralised here so the wizard shell can render the
 * navigation footer without re-implementing the rules from each step.
 */
export function isStepValid(state: WizardState, step: number): boolean {
  switch (step) {
    case 0:
      // Name + slug present, slug syntactically valid, availability
      // probe is either "free" or "idle" (no live check yet — the user
      // probably tabbed past quickly).
      if (state.name.trim().length === 0) return false;
      if (state.slug.trim().length === 0) return false;
      if (!/^[a-z][a-z0-9-]*$/.test(state.slug)) return false;
      if (state.slugAvailability.state === "taken") return false;
      if (state.slugAvailability.state === "checking") return false;
      return true;
    case 1:
      return (
        state.when_used.trim().length > 0 &&
        state.how_behaves.trim().length > 0 &&
        state.interactions.trim().length > 0 &&
        state.information.trim().length > 0
      );
    case 2:
    case 3:
      // Both props + code steps are optional — always passable.
      return true;
    case 4:
      // Review step — must satisfy the prior gates. Recursing is fine,
      // step depth is tiny.
      return isStepValid(state, 0) && isStepValid(state, 1);
    default:
      return false;
  }
}

export const STEP_TITLES: ReadonlyArray<string> = [
  "Identity",
  "Prose",
  "Props",
  "Code",
  "Review",
];
