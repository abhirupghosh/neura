/**
 * Component test for <FlowPagesList> — verifies add / delete / toggle
 * paths.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  FlowPageRow,
  FlowPagePatchInput,
  FlowPageCreateInput,
} from "@/lib/design-system/composition";

interface AddCall {
  flowSlug: string;
  input: FlowPageCreateInput;
}
interface PatchCall {
  junctionId: string;
  patch: FlowPagePatchInput;
}
interface DeleteCall {
  junctionId: string;
}

const addCalls: AddCall[] = [];
const patchCalls: PatchCall[] = [];
const deleteCalls: DeleteCall[] = [];

const makeRow = (id: string, position: number): FlowPageRow => ({
  id,
  flow_id: "f-1",
  page_id: `p-${id}`,
  position,
  is_entry: false,
  is_exit: false,
  transitions: null,
});

vi.mock("@/lib/design-system/composition", () => ({
  addFlowPage: async (flowSlug: string, input: FlowPageCreateInput) => {
    addCalls.push({ flowSlug, input });
    return makeRow("new", 99);
  },
  patchFlowPage: async (junctionId: string, patch: FlowPagePatchInput) => {
    patchCalls.push({ junctionId, patch });
    return makeRow(junctionId, 1);
  },
  deleteFlowPage: async (junctionId: string) => {
    deleteCalls.push({ junctionId });
  },
  reorderFlowPages: async () => [],
}));

vi.mock("@/lib/design-system/hooks", () => ({
  usePages: () => ({
    data: [
      {
        id: "p-x",
        slug: "checkout-page",
        name: "Checkout",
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
        surface: "workshop",
        parent_page_id: null,
        route_path: "/checkout",
        purpose: null,
        description: null,
      },
    ],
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

import { FlowPagesList, type FlowPageItem } from "../flow-pages-list";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  addCalls.length = 0;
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

const items: FlowPageItem[] = [
  {
    id: "j-x",
    position: 1,
    is_entry: false,
    is_exit: false,
    page: { id: "p-x", slug: "intro", name: "Intro" },
  },
];

describe("<FlowPagesList>", () => {
  it("toggling is_entry PATCHes the junction with is_entry=true", async () => {
    await mount(<FlowPagesList flowSlug="onboarding" items={items} />);
    const cb = container.querySelector(
      "[data-testid='entry-j-x']",
    ) as HTMLInputElement;
    expect(cb).toBeTruthy();
    await act(async () => {
      cb.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(patchCalls.length).toBe(1);
    expect(patchCalls[0].patch.is_entry).toBe(true);
  });

  it("deleting a row issues DELETE /flow-pages/{id}", async () => {
    await mount(<FlowPagesList flowSlug="onboarding" items={items} />);
    const btn = container.querySelector(
      "[data-testid='delete-j-x']",
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(deleteCalls.length).toBe(1);
    expect(deleteCalls[0].junctionId).toBe("j-x");
  });

  it("picking a page from the AddPagePicker POSTs to /flows/{slug}/pages", async () => {
    await mount(<FlowPagesList flowSlug="onboarding" items={items} />);
    const trigger = container.querySelector(
      "[data-testid='add-page-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });
    const pick = container.querySelector(
      "[data-testid='add-page-pick-checkout-page']",
    ) as HTMLButtonElement;
    expect(pick).toBeTruthy();
    await act(async () => {
      pick.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(addCalls.length).toBe(1);
    expect(addCalls[0].flowSlug).toBe("onboarding");
    expect(addCalls[0].input.page_slug).toBe("checkout-page");
  });
});
