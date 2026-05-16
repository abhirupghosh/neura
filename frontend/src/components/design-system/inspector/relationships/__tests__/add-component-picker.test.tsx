/**
 * Component test for <AddComponentPicker>.
 *
 * Verifies:
 *   - Collapsed state shows a "+ Add component" trigger only.
 *   - Expanded state lists components from ``useComponents()``.
 *   - Typing in the search field filters by slug/name/category.
 *   - Clicking a result fires ``onPick`` with the chosen slug and
 *     collapses the picker.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { DSComponent } from "@/lib/design-system/types";

// ---------- Module-level mock state ----------

const sampleComponents: DSComponent[] = [
  {
    id: "c1",
    slug: "button",
    name: "Button",
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "approved",
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    category: "action",
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: null,
  },
  {
    id: "c2",
    slug: "spinner",
    name: "Spinner",
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "approved",
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    category: "feedback",
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: null,
  },
  {
    id: "c3",
    slug: "input-text",
    name: "Input",
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "approved",
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    category: "form",
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: null,
  },
];

vi.mock("@/lib/design-system/hooks", () => ({
  useComponents: () => ({
    data: sampleComponents,
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
}));

import { AddComponentPicker } from "../add-component-picker";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

// React 19 uses ``input`` event for synthetic ``onChange``. Trigger the
// native ``input`` event after mutating ``value`` directly.
function setValue(el: HTMLInputElement, next: string) {
  const nativeSetter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )?.set;
  nativeSetter?.call(el, next);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

// ---------- Tests ----------

describe("<AddComponentPicker>", () => {
  it("starts collapsed and expands on click", async () => {
    const onPick = vi.fn().mockResolvedValue(undefined);
    await mount(<AddComponentPicker onPick={onPick} />);

    expect(
      container.querySelector("[data-testid='add-component-trigger']"),
    ).toBeTruthy();
    expect(
      container.querySelector("[data-testid='add-component-picker']"),
    ).toBeNull();

    const trigger = container.querySelector(
      "[data-testid='add-component-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    expect(
      container.querySelector("[data-testid='add-component-picker']"),
    ).toBeTruthy();
  });

  it("filters by search input", async () => {
    const onPick = vi.fn().mockResolvedValue(undefined);
    await mount(<AddComponentPicker onPick={onPick} />);
    const trigger = container.querySelector(
      "[data-testid='add-component-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    // Before filtering: all three are present.
    expect(
      container.querySelector("[data-testid='add-component-pick-button']"),
    ).toBeTruthy();
    expect(
      container.querySelector("[data-testid='add-component-pick-spinner']"),
    ).toBeTruthy();
    expect(
      container.querySelector("[data-testid='add-component-pick-input-text']"),
    ).toBeTruthy();

    const search = container.querySelector(
      "[data-testid='add-component-search']",
    ) as HTMLInputElement;
    await act(async () => {
      setValue(search, "spin");
    });

    expect(
      container.querySelector("[data-testid='add-component-pick-button']"),
    ).toBeNull();
    expect(
      container.querySelector("[data-testid='add-component-pick-spinner']"),
    ).toBeTruthy();
    expect(
      container.querySelector("[data-testid='add-component-pick-input-text']"),
    ).toBeNull();
  });

  it("fires onPick with the chosen slug and collapses", async () => {
    const onPick = vi.fn().mockResolvedValue(undefined);
    await mount(<AddComponentPicker onPick={onPick} />);
    const trigger = container.querySelector(
      "[data-testid='add-component-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });
    const btn = container.querySelector(
      "[data-testid='add-component-pick-spinner']",
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(onPick).toHaveBeenCalledWith("spinner");
    // After a pick, the picker collapses back to the trigger.
    expect(
      container.querySelector("[data-testid='add-component-trigger']"),
    ).toBeTruthy();
  });
});
