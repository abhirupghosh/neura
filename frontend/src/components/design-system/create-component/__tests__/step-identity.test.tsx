/**
 * Component test for <StepIdentity>.
 *
 * Locks in name → slug derivation, manual slug edit detaching from
 * the auto-derive track, syntax-error rendering, and the debounced
 * availability probe.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

// Module-level mock state.
let mockAvailable: boolean | "throw" = true;
const checkCalls: string[] = [];

vi.mock("@/lib/design-system/create-component", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/create-component")
  >("@/lib/design-system/create-component");
  return {
    ...actual,
    checkSlugAvailable: async (slug: string): Promise<boolean> => {
      checkCalls.push(slug);
      if (mockAvailable === "throw") throw new Error("network");
      return mockAvailable;
    },
  };
});

import { StepIdentity } from "../step-identity";
import { makeInitialState, type WizardState } from "../wizard-state";

let container: HTMLDivElement;
let root: Root;
let state: WizardState;

function patch(next: Partial<WizardState>) {
  state = { ...state, ...next };
}

async function mount(): Promise<void> {
  await act(async () => {
    root.render(<StepIdentity state={state} onChange={patch} />);
  });
}

async function rerender(): Promise<void> {
  await act(async () => {
    root.render(<StepIdentity state={state} onChange={patch} />);
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  state = makeInitialState();
  mockAvailable = true;
  checkCalls.length = 0;
  vi.useFakeTimers();
});

afterEach(async () => {
  vi.useRealTimers();
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

function typeInto(el: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("<StepIdentity>", () => {
  it("derives the slug from the name while slugAuto is true", async () => {
    await mount();

    const nameInput = container.querySelector(
      "[data-testid='step-identity-name']",
    ) as HTMLInputElement;
    await act(async () => {
      typeInto(nameInput, "Action Button");
    });
    await rerender();

    expect(state.name).toBe("Action Button");
    expect(state.slug).toBe("action-button");
  });

  it("detaches slug from name once the user edits the slug directly", async () => {
    await mount();
    const nameInput = container.querySelector(
      "[data-testid='step-identity-name']",
    ) as HTMLInputElement;
    await act(async () => typeInto(nameInput, "Action Button"));
    await rerender();
    expect(state.slug).toBe("action-button");

    const slugInput = container.querySelector(
      "[data-testid='step-identity-slug'] , [data-testid='step-identity-slug']",
    ) as HTMLInputElement;
    await act(async () => typeInto(slugInput, "primary-cta"));
    await rerender();

    expect(state.slug).toBe("primary-cta");
    expect(state.slugAuto).toBe(false);

    // Subsequent name changes do not overwrite the slug.
    await act(async () => typeInto(nameInput, "Something Else"));
    await rerender();
    expect(state.slug).toBe("primary-cta");
  });

  it("flags an invalid slug shape", async () => {
    await mount();
    const slugInput = container.querySelector(
      "[data-testid='step-identity-slug']",
    ) as HTMLInputElement;
    await act(async () => typeInto(slugInput, "Invalid Slug!"));
    await rerender();

    expect(
      container.querySelector("[data-testid='step-identity-slug-syntax-error']"),
    ).not.toBeNull();
  });

  it("probes availability and marks the slug taken on a 200 response", async () => {
    mockAvailable = false; // slug already exists
    await mount();
    const slugInput = container.querySelector(
      "[data-testid='step-identity-slug']",
    ) as HTMLInputElement;
    await act(async () => typeInto(slugInput, "button"));
    await rerender();

    // Burn the debounce + microtasks.
    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    await act(async () => {
      await Promise.resolve();
    });
    await rerender();

    expect(checkCalls).toContain("button");
    expect(state.slugAvailability.state).toBe("taken");
  });

  it("marks the slug free when the probe 404s", async () => {
    mockAvailable = true;
    await mount();
    const slugInput = container.querySelector(
      "[data-testid='step-identity-slug']",
    ) as HTMLInputElement;
    await act(async () => typeInto(slugInput, "fresh-component"));
    await rerender();

    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    await act(async () => {
      await Promise.resolve();
    });
    await rerender();

    expect(state.slugAvailability.state).toBe("free");
  });
});
