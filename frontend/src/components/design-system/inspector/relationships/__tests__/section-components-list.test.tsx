/**
 * Component test for <SectionComponentsList> — the section-side editor
 * for the ``section_components`` junction.
 *
 * Covers:
 *   - Rendering rows in position order (1-indexed via data-position).
 *   - Drag-drop reorder → POST /sections/{slug}/components/reorder
 *     body shape ({ ordered_junction_ids: [...new order...] }).
 *   - Delete row → DELETE /section-components/{id} (no body).
 *   - Slot rename (blur) → PATCH /section-components/{id}.
 *
 * We mock the composition fetcher at the module boundary so the test
 * stays in unit-test territory (no proxy round-trip, no real SWR).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  SectionComponentRow,
  SectionComponentPatchInput,
} from "@/lib/design-system/composition";

// ---------- Module-level mock state ----------

interface ReorderCall {
  sectionSlug: string;
  orderedJunctionIds: string[];
}
interface PatchCall {
  junctionId: string;
  patch: SectionComponentPatchInput;
}
interface DeleteCall {
  junctionId: string;
}

const reorderCalls: ReorderCall[] = [];
const patchCalls: PatchCall[] = [];
const deleteCalls: DeleteCall[] = [];

const makeRow = (id: string, position: number): SectionComponentRow => ({
  id,
  section_id: "sec-1",
  component_id: `comp-${id}`,
  position,
  slot_name: null,
  props_override: null,
  agent_notes: null,
});

vi.mock("@/lib/design-system/composition", () => ({
  reorderSectionComponents: async (
    sectionSlug: string,
    orderedJunctionIds: string[],
  ) => {
    reorderCalls.push({ sectionSlug, orderedJunctionIds });
    return orderedJunctionIds.map((id, idx) => makeRow(id, idx + 1));
  },
  patchSectionComponent: async (
    junctionId: string,
    patch: SectionComponentPatchInput,
  ) => {
    patchCalls.push({ junctionId, patch });
    return makeRow(junctionId, 1);
  },
  deleteSectionComponent: async (junctionId: string) => {
    deleteCalls.push({ junctionId });
  },
  addSectionComponent: async (): Promise<SectionComponentRow> =>
    makeRow("new", 99),
}));

// SWR for AddComponentPicker — return an empty list so the picker is
// available but contributes no clicks for this test.
vi.mock("@/lib/design-system/hooks", () => ({
  useComponents: () => ({
    data: [],
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
  useSections: () => ({
    data: [],
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
  usePages: () => ({
    data: [],
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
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

import {
  SectionComponentsList,
  type SectionComponentItem,
} from "../section-components-list";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  reorderCalls.length = 0;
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

const sampleItems: SectionComponentItem[] = [
  {
    id: "j-a",
    position: 1,
    slot_name: "primary",
    props_override: null,
    agent_notes: null,
    component: { id: "c-a", slug: "button", name: "Button" },
  },
  {
    id: "j-b",
    position: 2,
    slot_name: null,
    props_override: null,
    agent_notes: null,
    component: { id: "c-b", slug: "input", name: "Input" },
  },
  {
    id: "j-c",
    position: 3,
    slot_name: null,
    props_override: null,
    agent_notes: null,
    component: { id: "c-c", slug: "spinner", name: "Spinner" },
  },
];

function makeDragEvent(): {
  preventDefault: () => void;
  dataTransfer: {
    setData: () => void;
    effectAllowed: string;
    dropEffect: string;
  };
} {
  return {
    preventDefault: () => {},
    dataTransfer: {
      setData: () => {},
      effectAllowed: "move",
      dropEffect: "move",
    },
  };
}

// ---------- Tests ----------

describe("<SectionComponentsList>", () => {
  it("renders one row per junction in position order", async () => {
    await mount(
      <SectionComponentsList sectionSlug="my-section" items={sampleItems} />,
    );

    const rows = container.querySelectorAll(
      "[data-testid^='section-component-row-']",
    );
    expect(rows.length).toBe(3);
    expect(rows[0].getAttribute("data-testid")).toBe(
      "section-component-row-j-a",
    );
    expect(rows[0].getAttribute("data-position")).toBe("1");
    expect(rows[2].getAttribute("data-testid")).toBe(
      "section-component-row-j-c",
    );
    expect(rows[2].getAttribute("data-position")).toBe("3");
  });

  it("issues a reorder POST with the new junction-id order after drop", async () => {
    const onMutated = vi.fn().mockResolvedValue(undefined);
    await mount(
      <SectionComponentsList
        sectionSlug="my-section"
        items={sampleItems}
        onMutated={onMutated}
      />,
    );

    // Simulate dragging row "j-a" onto row "j-c". The drag handlers are
    // attached via React synthetic events, but the underlying behavior
    // is plain — we drive each event directly through the component's
    // exposed handlers.
    //
    // Easiest path: dispatch the React event by directly calling the
    // handlers via .dispatchEvent on the row. happy-dom supports
    // ``new Event("dragstart")`` etc.
    const rowA = container.querySelector(
      "[data-testid='section-component-row-j-a']",
    ) as HTMLElement;
    const rowC = container.querySelector(
      "[data-testid='section-component-row-j-c']",
    ) as HTMLElement;
    expect(rowA).toBeTruthy();
    expect(rowC).toBeTruthy();

    // React 19 attaches listeners on the root container in delegated
    // mode. Construct a DragEvent-like object via dispatchEvent. happy-dom
    // doesn't ship a full DragEvent; we route through a CustomEvent and
    // poke ``dataTransfer`` on the event manually.
    await act(async () => {
      const start = new Event("dragstart", { bubbles: true });
      Object.defineProperty(start, "dataTransfer", {
        value: makeDragEvent().dataTransfer,
      });
      rowA.dispatchEvent(start);
    });

    await act(async () => {
      const over = new Event("dragover", { bubbles: true, cancelable: true });
      Object.defineProperty(over, "dataTransfer", {
        value: makeDragEvent().dataTransfer,
      });
      rowC.dispatchEvent(over);
    });

    await act(async () => {
      const drop = new Event("drop", { bubbles: true, cancelable: true });
      Object.defineProperty(drop, "dataTransfer", {
        value: makeDragEvent().dataTransfer,
      });
      rowC.dispatchEvent(drop);
    });

    // Give the optimistic-then-await chain a tick.
    await act(async () => {
      await Promise.resolve();
    });

    expect(reorderCalls.length).toBe(1);
    expect(reorderCalls[0].sectionSlug).toBe("my-section");
    // j-a was moved to where j-c was, so order becomes [j-b, j-c, j-a].
    expect(reorderCalls[0].orderedJunctionIds).toEqual(["j-b", "j-c", "j-a"]);
    expect(onMutated).toHaveBeenCalled();
  });

  it("calls DELETE when a delete button is clicked", async () => {
    const onMutated = vi.fn().mockResolvedValue(undefined);
    await mount(
      <SectionComponentsList
        sectionSlug="my-section"
        items={sampleItems}
        onMutated={onMutated}
      />,
    );
    const del = container.querySelector(
      "[data-testid='delete-j-b']",
    ) as HTMLButtonElement;
    expect(del).toBeTruthy();
    await act(async () => {
      del.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(deleteCalls.length).toBe(1);
    expect(deleteCalls[0].junctionId).toBe("j-b");
    expect(onMutated).toHaveBeenCalled();
  });

  it("Move-up button POSTs the swapped order", async () => {
    const onMutated = vi.fn().mockResolvedValue(undefined);
    await mount(
      <SectionComponentsList
        sectionSlug="my-section"
        items={sampleItems}
        onMutated={onMutated}
      />,
    );

    // Click "Move up" on j-c (3rd row). New order: [j-a, j-c, j-b].
    const upBtn = container.querySelector(
      "[data-testid='move-up-j-c']",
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
    expect(reorderCalls[0].sectionSlug).toBe("my-section");
    expect(reorderCalls[0].orderedJunctionIds).toEqual(["j-a", "j-c", "j-b"]);
    expect(onMutated).toHaveBeenCalled();
  });

  it("first row's Move-up button is disabled and out of tab order", async () => {
    await mount(
      <SectionComponentsList sectionSlug="my-section" items={sampleItems} />,
    );
    const upBtn = container.querySelector(
      "[data-testid='move-up-j-a']",
    ) as HTMLButtonElement;
    expect(upBtn).toBeTruthy();
    expect(upBtn.disabled).toBe(true);
    expect(upBtn.getAttribute("tabindex")).toBe("-1");

    // Clicking the disabled button must not fire a reorder POST. Native
    // HTMLButtonElement.click() respects the disabled attribute and is a
    // no-op, so we just assert no call was made.
    await act(async () => {
      upBtn.click();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(reorderCalls.length).toBe(0);
  });

  it("last row's Move-down button is disabled and out of tab order", async () => {
    await mount(
      <SectionComponentsList sectionSlug="my-section" items={sampleItems} />,
    );
    const downBtn = container.querySelector(
      "[data-testid='move-down-j-c']",
    ) as HTMLButtonElement;
    expect(downBtn).toBeTruthy();
    expect(downBtn.disabled).toBe(true);
    expect(downBtn.getAttribute("tabindex")).toBe("-1");
  });

  it("Cmd+ArrowDown on a focused drag handle moves its row down", async () => {
    const onMutated = vi.fn().mockResolvedValue(undefined);
    await mount(
      <SectionComponentsList
        sectionSlug="my-section"
        items={sampleItems}
        onMutated={onMutated}
      />,
    );
    const handleA = container.querySelector(
      "[data-testid='drag-handle-j-a']",
    ) as HTMLElement;
    expect(handleA).toBeTruthy();
    await act(async () => {
      const evt = new KeyboardEvent("keydown", {
        bubbles: true,
        cancelable: true,
        key: "ArrowDown",
        metaKey: true,
      });
      handleA.dispatchEvent(evt);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(reorderCalls.length).toBe(1);
    expect(reorderCalls[0].orderedJunctionIds).toEqual(["j-b", "j-a", "j-c"]);
  });

  it("PATCHes slot_name on blur of the slot input", async () => {
    await mount(
      <SectionComponentsList sectionSlug="my-section" items={sampleItems} />,
    );
    const slot = container.querySelector(
      "[data-testid='slot-j-a']",
    ) as HTMLInputElement;
    expect(slot).toBeTruthy();
    // React 19 reads ``onBlur`` through its synthetic event system, which
    // listens for ``focusout`` (not ``blur``) on the root container. We
    // dispatch a bubbling ``focusout`` so the synthetic ``onBlur`` fires.
    slot.value = "footer-cta";
    await act(async () => {
      slot.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(patchCalls.length).toBe(1);
    expect(patchCalls[0].junctionId).toBe("j-a");
    expect(patchCalls[0].patch.slot_name).toBe("footer-cta");
  });
});
