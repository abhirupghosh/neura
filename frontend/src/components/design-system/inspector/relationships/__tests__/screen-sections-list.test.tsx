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
const patchCalls: PatchCall[] = [];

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
  reorderScreenSections: async () => [],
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
});
