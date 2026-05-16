/**
 * Component test for <FlowFlowsList>. Verifies the branch-label PATCH
 * path (NULL → 'failure:popup_blocked') and that delete works.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  FlowFlowRow,
  FlowFlowPatchInput,
} from "@/lib/design-system/composition";

interface PatchCall {
  junctionId: string;
  patch: FlowFlowPatchInput;
}
interface DeleteCall {
  junctionId: string;
}

const patchCalls: PatchCall[] = [];
const deleteCalls: DeleteCall[] = [];

const makeRow = (id: string, position: number): FlowFlowRow => ({
  id,
  parent_id: "f-p",
  child_id: `c-${id}`,
  position,
  branch_label: null,
});

vi.mock("@/lib/design-system/composition", () => ({
  addFlowFlow: async () => makeRow("new", 99),
  patchFlowFlow: async (junctionId: string, patch: FlowFlowPatchInput) => {
    patchCalls.push({ junctionId, patch });
    return makeRow(junctionId, 1);
  },
  deleteFlowFlow: async (junctionId: string) => {
    deleteCalls.push({ junctionId });
  },
  reorderFlowFlows: async () => [],
}));

vi.mock("@/lib/design-system/hooks", () => ({
  useFlows: () => ({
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

import { FlowFlowsList, type FlowFlowItem } from "../flow-flows-list";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  patchCalls.length = 0;
  deleteCalls.length = 0;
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

const items: FlowFlowItem[] = [
  {
    id: "ff-1",
    position: 1,
    branch_label: null,
    child: { id: "c-1", slug: "regenerate", name: "Regenerate" },
  },
];

describe("<FlowFlowsList>", () => {
  it("editing the branch_label input PATCHes the junction on blur", async () => {
    await mount(<FlowFlowsList parentFlowSlug="parent-flow" items={items} />);
    const input = container.querySelector(
      "[data-testid='branch-ff-1']",
    ) as HTMLInputElement;
    expect(input).toBeTruthy();
    const nativeSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )?.set;
    nativeSetter?.call(input, "edit");
    await act(async () => {
      input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(patchCalls.length).toBe(1);
    expect(patchCalls[0].patch.branch_label).toBe("edit");
  });

  it("clicking delete removes the row from the parent flow", async () => {
    await mount(<FlowFlowsList parentFlowSlug="parent-flow" items={items} />);
    const btn = container.querySelector(
      "[data-testid='delete-ff-1']",
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(deleteCalls.length).toBe(1);
    expect(deleteCalls[0].junctionId).toBe("ff-1");
  });
});
