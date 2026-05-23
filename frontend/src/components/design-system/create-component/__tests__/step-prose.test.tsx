/**
 * Component test for <StepProse>.
 *
 * Verifies all four prose textareas render, accept input, and that
 * the wizard-state validity predicate gates the "Next" button until
 * every prose field has at least one character.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { StepProse } from "../step-prose";
import { isStepValid, makeInitialState, type WizardState } from "../wizard-state";

let container: HTMLDivElement;
let root: Root;
let state: WizardState;

function patch(next: Partial<WizardState>) {
  state = { ...state, ...next };
}

async function mount(): Promise<void> {
  await act(async () => {
    root.render(<StepProse state={state} onChange={patch} />);
  });
}

async function rerender(): Promise<void> {
  await act(async () => {
    root.render(<StepProse state={state} onChange={patch} />);
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  state = makeInitialState();
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

function typeInto(el: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("<StepProse>", () => {
  it("renders all four prose fields with tooltips", async () => {
    await mount();
    for (const field of [
      "when_used",
      "how_behaves",
      "interactions",
      "information",
    ] as const) {
      expect(
        container.querySelector(`[data-testid='step-prose-${field}-input']`),
      ).not.toBeNull();
      expect(
        container.querySelector(`[data-testid='step-prose-${field}-tooltip']`),
      ).not.toBeNull();
    }
  });

  it("gates step validity on every field being non-empty", async () => {
    await mount();
    expect(isStepValid(state, 1)).toBe(false);

    // Fill three of four — still invalid.
    patch({ when_used: "x", how_behaves: "y", interactions: "z" });
    expect(isStepValid(state, 1)).toBe(false);

    patch({ information: "w" });
    expect(isStepValid(state, 1)).toBe(true);
  });

  it("propagates textarea edits through onChange", async () => {
    await mount();
    const input = container.querySelector(
      "[data-testid='step-prose-when_used-input']",
    ) as HTMLTextAreaElement;
    await act(async () => typeInto(input, "Use this when you need a CTA"));
    await rerender();

    expect(state.when_used).toBe("Use this when you need a CTA");
  });

  it("treats whitespace-only values as invalid", async () => {
    patch({
      when_used: "   ",
      how_behaves: "  ",
      interactions: "\t",
      information: "\n",
    });
    expect(isStepValid(state, 1)).toBe(false);
  });
});
