/**
 * Component test for <StepPropsSchema>.
 *
 * Verifies "+ Add prop" inserts a row, edits flow through to the
 * live JSON preview, and the skip toggle clears rows + flips the
 * banner.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { StepPropsSchema } from "../step-props-schema";
import { makeInitialState, type WizardState } from "../wizard-state";
import { rowsToPayload } from "../props-schema-builder";

let container: HTMLDivElement;
let root: Root;
let state: WizardState;

function patch(next: Partial<WizardState>) {
  state = { ...state, ...next };
}

async function rerender(): Promise<void> {
  await act(async () => {
    root.render(<StepPropsSchema state={state} onChange={patch} />);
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

function typeInto(el: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("<StepPropsSchema>", () => {
  it("renders an initial empty row so the user has something to type into", async () => {
    await rerender();
    const rows = container.querySelectorAll("[data-testid='props-schema-row']");
    expect(rows.length).toBe(1);
  });

  it("Add prop appends a new row", async () => {
    await rerender();
    const addButton = container.querySelector(
      "[data-testid='props-schema-add']",
    ) as HTMLButtonElement;

    // Type a name into the existing starter row first so it lands in
    // state.propRows; otherwise the next render keeps generating a
    // fresh starter row.
    const nameInput = container.querySelector(
      "[data-testid='props-schema-row-name']",
    ) as HTMLInputElement;
    await act(async () => typeInto(nameInput, "label"));
    await rerender();

    await act(async () => {
      addButton.click();
    });
    await rerender();

    const rows = container.querySelectorAll("[data-testid='props-schema-row']");
    expect(rows.length).toBe(2);
  });

  it("updates the JSON preview as the user edits a row", async () => {
    await rerender();

    const nameInput = container.querySelector(
      "[data-testid='props-schema-row-name']",
    ) as HTMLInputElement;
    await act(async () => typeInto(nameInput, "label"));
    await rerender();

    const defaultInput = container.querySelector(
      "[data-testid='props-schema-row-default']",
    ) as HTMLInputElement;
    await act(async () => typeInto(defaultInput, "Click me"));
    await rerender();

    const preview = container.querySelector(
      "[data-testid='step-props-preview-schema']",
    ) as HTMLElement;
    expect(preview.textContent).toContain('"label"');
    expect(preview.textContent).toContain('"string"');

    const defaultsPreview = container.querySelector(
      "[data-testid='step-props-preview-defaults']",
    ) as HTMLElement;
    expect(defaultsPreview.textContent).toContain("Click me");
  });

  it("serializes a string-typed row with enum into props_schema.enum", () => {
    const payload = rowsToPayload([
      {
        id: "r1",
        name: "variant",
        type: "string",
        defaultText: "primary",
        enumText: "primary, ghost, destructive",
      },
    ]);
    expect(payload.props_schema).toEqual({
      variant: {
        type: "string",
        enum: ["primary", "ghost", "destructive"],
        default: "primary",
      },
    });
    expect(payload.default_props).toEqual({ variant: "primary" });
  });

  it("Skip props button flips to the skipped banner", async () => {
    await rerender();
    const skipButton = container.querySelector(
      "[data-testid='step-props-skip']",
    ) as HTMLButtonElement;
    await act(async () => {
      skipButton.click();
    });
    await rerender();

    expect(
      container.querySelector("[data-testid='step-props-skipped-banner']"),
    ).not.toBeNull();
    expect(state.propsSkipped).toBe(true);
  });
});
