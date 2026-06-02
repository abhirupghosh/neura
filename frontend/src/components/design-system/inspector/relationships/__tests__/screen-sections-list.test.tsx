/**
 * Component test for <ScreenSectionsList>.
 *
 * Covers the screen-side slot dropdown behavior. Picking a shell area
 * from the ``<select>`` fires PATCH /screen-sections/{id} with the
 * chosen ``slot_name``.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  ScreenSectionRow,
  ScreenSectionPatchInput,
} from "@/lib/design-system/composition";

interface PatchCall {
  junctionId: string;
  patch: ScreenSectionPatchInput;
}
interface ReorderCall {
  screenSlug: string;
  orderedJunctionIds: string[];
}
const patchCalls: PatchCall[] = [];
const reorderCalls: ReorderCall[] = [];

const makeRow = (id: string, position: number): ScreenSectionRow => ({
  id,
  screen_id: "scr-1",
  section_id: `sec-${id}`,
  position,
  slot_name: null,
  shell_area: null,
  config_override: null,
  props_override: null,
});

vi.mock("@/lib/design-system/composition", () => ({
  patchScreenSection: async (
    junctionId: string,
    patch: ScreenSectionPatchInput,
  ) => {
    patchCalls.push({ junctionId, patch });
    return makeRow(junctionId, 1);
  },
  reorderScreenSections: async (
    screenSlug: string,
    orderedJunctionIds: string[],
  ) => {
    reorderCalls.push({ screenSlug, orderedJunctionIds });
    return [];
  },
  deleteScreenSection: async () => undefined,
  addScreenSection: async () => makeRow("new", 99),
}));

vi.mock("@/lib/design-system/hooks", () => ({
  useSections: () => ({
    data: [],
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
}));

vi.mock("../../toast", () => ({
  useInspectorToast: () => ({ showToast: vi.fn() }),
  InspectorToastProvider: ({ children }: { children: React.ReactNode }) =>
    children,
}));

import {
  ScreenSectionsList,
  type ScreenSectionItem,
} from "../screen-sections-list";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  patchCalls.length = 0;
  reorderCalls.length = 0;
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

const items: ScreenSectionItem[] = [
  {
    id: "j-1",
    position: 1,
    slot_name: null,
    shell_area: null,
    props_override: null,
    section: { id: "s-1", slug: "topbar", name: "Topbar" },
  },
];

const tripleItems: ScreenSectionItem[] = [
  {
    id: "ss-1",
    position: 1,
    slot_name: null,
    shell_area: null,
    props_override: null,
    section: { id: "s-1", slug: "topbar", name: "Topbar" },
  },
  {
    id: "ss-2",
    position: 2,
    slot_name: null,
    shell_area: null,
    props_override: null,
    section: { id: "s-2", slug: "hero", name: "Hero" },
  },
  {
    id: "ss-3",
    position: 3,
    slot_name: null,
    shell_area: null,
    props_override: null,
    section: { id: "s-3", slug: "footer", name: "Footer" },
  },
];

describe("<ScreenSectionsList>", () => {
  it("changing the slot dropdown PATCHes the junction", async () => {
    await mount(<ScreenSectionsList screenSlug="my-screen" items={items} />);

    const sel = container.querySelector(
      "[data-testid='slot-j-1']",
    ) as HTMLSelectElement;
    expect(sel).toBeTruthy();
    expect(sel.value).toBe("");
    await act(async () => {
      const nativeSetter = Object.getOwnPropertyDescriptor(
        window.HTMLSelectElement.prototype,
        "value",
      )?.set;
      nativeSetter?.call(sel, "header");
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(patchCalls.length).toBe(1);
    expect(patchCalls[0].junctionId).toBe("j-1");
    expect(patchCalls[0].patch.slot_name).toBe("header");
  });

  it("Move-up button POSTs the swapped order", async () => {
    await mount(
      <ScreenSectionsList screenSlug="my-screen" items={tripleItems} />,
    );
    const upBtn = container.querySelector(
      "[data-testid='move-up-ss-3']",
    ) as HTMLButtonElement;
    expect(upBtn).toBeTruthy();
    expect(upBtn.disabled).toBe(false);
    await act(async () => {
      upBtn.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(reorderCalls.length).toBe(1);
    expect(reorderCalls[0].screenSlug).toBe("my-screen");
    expect(reorderCalls[0].orderedJunctionIds).toEqual([
      "ss-1",
      "ss-3",
      "ss-2",
    ]);
  });

  it("first row Move-up is disabled, last row Move-down is disabled", async () => {
    await mount(
      <ScreenSectionsList screenSlug="my-screen" items={tripleItems} />,
    );
    const firstUp = container.querySelector(
      "[data-testid='move-up-ss-1']",
    ) as HTMLButtonElement;
    const lastDown = container.querySelector(
      "[data-testid='move-down-ss-3']",
    ) as HTMLButtonElement;
    expect(firstUp.disabled).toBe(true);
    expect(firstUp.getAttribute("tabindex")).toBe("-1");
    expect(lastDown.disabled).toBe(true);
    expect(lastDown.getAttribute("tabindex")).toBe("-1");
  });

  it("Cmd+ArrowDown on the focused drag handle moves the row down", async () => {
    await mount(
      <ScreenSectionsList screenSlug="my-screen" items={tripleItems} />,
    );
    const row = container.querySelector(
      "[data-testid='screen-section-row-ss-1']",
    ) as HTMLElement;
    const dragHandle = row.querySelector(
      "[data-testid='drag-handle']",
    ) as HTMLElement;
    await act(async () => {
      const evt = new KeyboardEvent("keydown", {
        bubbles: true,
        cancelable: true,
        key: "ArrowDown",
        metaKey: true,
      });
      dragHandle.dispatchEvent(evt);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(reorderCalls.length).toBe(1);
    expect(reorderCalls[0].orderedJunctionIds).toEqual([
      "ss-2",
      "ss-1",
      "ss-3",
    ]);
  });
});
