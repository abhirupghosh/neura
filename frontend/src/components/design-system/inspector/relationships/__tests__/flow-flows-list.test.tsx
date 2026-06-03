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

interface ReorderCall {
  parentFlowSlug: string;
  orderedJunctionIds: string[];
}

const patchCalls: PatchCall[] = [];
const deleteCalls: DeleteCall[] = [];
const reorderCalls: ReorderCall[] = [];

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
  reorderFlowFlows: async (
    parentFlowSlug: string,
    orderedJunctionIds: string[],
  ) => {
    reorderCalls.push({ parentFlowSlug, orderedJunctionIds });
    return [];
  },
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

const items: FlowFlowItem[] = [
  {
    id: "ff-1",
    position: 1,
    branch_label: null,
    child: { id: "c-1", slug: "regenerate", name: "Regenerate" },
  },
];

const tripleItems: FlowFlowItem[] = [
  {
    id: "ff-a",
    position: 1,
    branch_label: null,
    child: { id: "c-a", slug: "primary", name: "Primary" },
  },
  {
    id: "ff-b",
    position: 2,
    branch_label: null,
    child: { id: "c-b", slug: "edit", name: "Edit" },
  },
  {
    id: "ff-c",
    position: 3,
    branch_label: null,
    child: { id: "c-c", slug: "regenerate", name: "Regenerate" },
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

  it("Move-up button POSTs the swapped order", async () => {
    await mount(
      <FlowFlowsList parentFlowSlug="parent-flow" items={tripleItems} />,
    );
    const upBtn = container.querySelector(
      "[data-testid='move-up-ff-c']",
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
    expect(reorderCalls[0].parentFlowSlug).toBe("parent-flow");
    expect(reorderCalls[0].orderedJunctionIds).toEqual([
      "ff-a",
      "ff-c",
      "ff-b",
    ]);
  });

  it("first row up is disabled, last row down is disabled", async () => {
    await mount(
      <FlowFlowsList parentFlowSlug="parent-flow" items={tripleItems} />,
    );
    const firstUp = container.querySelector(
      "[data-testid='move-up-ff-a']",
    ) as HTMLButtonElement;
    const lastDown = container.querySelector(
      "[data-testid='move-down-ff-c']",
    ) as HTMLButtonElement;
    expect(firstUp.disabled).toBe(true);
    expect(firstUp.getAttribute("tabindex")).toBe("-1");
    expect(lastDown.disabled).toBe(true);
    expect(lastDown.getAttribute("tabindex")).toBe("-1");
  });

  it("Cmd+ArrowDown on the focused drag handle moves the row down", async () => {
    await mount(
      <FlowFlowsList parentFlowSlug="parent-flow" items={tripleItems} />,
    );
    const row = container.querySelector(
      "[data-testid='flow-flow-row-ff-a']",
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
      "ff-b",
      "ff-a",
      "ff-c",
    ]);
  });
});
