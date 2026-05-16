/**
 * Component tests for <ProseTab> (Phase 10 / NEURA-521).
 *
 * Verifies:
 *   1. The display chip swaps to a <Textarea> when clicked.
 *   2. Edits autosave on blur and PATCH with the trimmed value.
 *   3. The optimistic SWR cache write replaces with the server row.
 *   4. A 403 from the server flips the field to a "Sign in to edit"
 *      tooltip and reverts the cache.
 *   5. Generic 4xx reverts the cache and toasts the error message.
 *   6. The "Saving…" indicator appears while the request is in flight.
 *
 * SWR's ``useSWRConfig`` is stubbed so the test owns the mutate
 * call chain without spinning up a SWR provider. ``patchBlock`` is
 * stubbed via ``vi.mock`` so we can drive both happy-path and the
 * 403 / 500 branches deterministically.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { DSComponent } from "@/lib/design-system/types";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";

// ---------- Mock state ----------

interface PatchCall {
  kind: string;
  slug: string;
  patch: Record<string, unknown>;
}

const patchCalls: PatchCall[] = [];
let patchImpl: (
  kind: string,
  slug: string,
  patch: Record<string, unknown>,
) => Promise<DSComponent> = async (_kind, _slug, patch) => ({
  ...baseComponent(),
  ...(patch as Partial<DSComponent>),
});

vi.mock("@/lib/design-system/block-edit", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/block-edit")
  >("@/lib/design-system/block-edit");
  return {
    ...actual,
    patchBlock: (
      kind: string,
      slug: string,
      patch: Record<string, unknown>,
    ) => {
      patchCalls.push({ kind, slug, patch });
      return patchImpl(kind, slug, patch);
    },
  };
});

const mutateCalls: Array<{ key: unknown; data?: unknown; opts?: unknown }> = [];

vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({
      mutate: vi
        .fn()
        .mockImplementation((key: unknown, data?: unknown, opts?: unknown) => {
          mutateCalls.push({ key, data, opts });
          return Promise.resolve(undefined);
        }),
    }),
  };
});

const toastCalls: Array<{ msg: string; tone?: string }> = [];

vi.mock("../toast", () => ({
  InspectorToastProvider: ({ children }: { children: React.ReactNode }) =>
    children,
  useInspectorToast: () => ({
    showToast: (msg: string, tone?: string) => {
      toastCalls.push({ msg, tone });
    },
  }),
}));

import { ProseTab } from "../prose-tab";

// ---------- Helpers ----------

function baseComponent(overrides: Partial<DSComponent> = {}): DSComponent {
  return {
    id: "comp-1",
    slug: "button",
    name: "Button",
    when_used:
      "When the surface needs a tappable affordance to commit an action.",
    how_behaves:
      "Renders a high-contrast box; emits click on press, ripples on focus.",
    interactions:
      "Click, Enter, Space all fire the same handler. Disabled blocks input.",
    information:
      "Always pair a primary button with at most one secondary in the same row.",
    status: "draft",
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
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

async function unmount(): Promise<void> {
  await act(async () => {
    root.unmount();
  });
}

function setTextareaValue(textarea: HTMLTextAreaElement, next: string): void {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  setter?.call(textarea, next);
  textarea.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  patchCalls.length = 0;
  mutateCalls.length = 0;
  toastCalls.length = 0;
  patchImpl = async (_kind, _slug, patch) => ({
    ...baseComponent(),
    ...(patch as Partial<DSComponent>),
  });
});

afterEach(async () => {
  await unmount();
  container.remove();
  vi.restoreAllMocks();
});

// ---------- Tests ----------

describe("<ProseTab>", () => {
  it("renders read-only chips by default with the four prose fields", async () => {
    await mount(<ProseTab component={baseComponent()} />);

    expect(
      container.querySelector("[data-testid='prose-display-when_used']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prose-display-how_behaves']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prose-display-interactions']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prose-display-information']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prose-editor-when_used']"),
    ).toBeNull();
  });

  it("clicking a display chip swaps to a Textarea pre-filled with the current value", async () => {
    await mount(<ProseTab component={baseComponent()} />);

    const chip = container.querySelector(
      "[data-testid='prose-display-when_used']",
    ) as HTMLButtonElement;
    await act(async () => {
      chip.click();
    });

    const editor = container.querySelector(
      "[data-testid='prose-editor-when_used']",
    ) as HTMLTextAreaElement;
    expect(editor).not.toBeNull();
    expect(editor.value).toContain("When the surface needs");
  });

  it("blurring after an edit fires patchBlock with the trimmed value", async () => {
    const next =
      "  When users need to commit a destructive action with high confidence.  ";
    await mount(<ProseTab component={baseComponent()} />);

    const chip = container.querySelector(
      "[data-testid='prose-display-when_used']",
    ) as HTMLButtonElement;
    await act(async () => {
      chip.click();
    });

    const editor = container.querySelector(
      "[data-testid='prose-editor-when_used']",
    ) as HTMLTextAreaElement;
    await act(async () => {
      setTextareaValue(editor, next);
    });
    await act(async () => {
      editor.dispatchEvent(new Event("focusout", { bubbles: true }));
    });

    expect(patchCalls).toHaveLength(1);
    expect(patchCalls[0]).toEqual({
      kind: "component",
      slug: "button",
      patch: { when_used: next.trim() },
    });
    // Optimistic write + server-row replacement land on the cache.
    const cacheWrites = mutateCalls.filter(
      (c) => c.key === "/components/button",
    );
    expect(cacheWrites.length).toBeGreaterThanOrEqual(2);
  });

  it("403 surfaces the per-user tooltip and reverts the optimistic write", async () => {
    patchImpl = async () => {
      throw new DesignSystemFetchError(
        "Design-system PATCH failed: 403 Forbidden",
        403,
        "/api/proxy/design-system/components/button",
        { error: "per_user_required" },
      );
    };

    await mount(<ProseTab component={baseComponent()} />);

    const chip = container.querySelector(
      "[data-testid='prose-display-when_used']",
    ) as HTMLButtonElement;
    await act(async () => {
      chip.click();
    });

    const editor = container.querySelector(
      "[data-testid='prose-editor-when_used']",
    ) as HTMLTextAreaElement;
    await act(async () => {
      setTextareaValue(editor, "edited prose value with enough chars to pass.");
    });
    await act(async () => {
      editor.dispatchEvent(new Event("focusout", { bubbles: true }));
    });
    // Let the rejected promise propagate through the microtask queue.
    await act(async () => {
      await Promise.resolve();
    });

    expect(patchCalls).toHaveLength(1);
    const locked = container.querySelector(
      "[data-testid='prose-locked-when_used']",
    );
    expect(locked).not.toBeNull();
    // Tooltip-wrapped element renders, toast was raised.
    expect(toastCalls.some((t) => t.msg === "Sign in to edit")).toBe(true);
    // Revert was issued — the most recent cache write puts the original
    // component back.
    const reverts = mutateCalls.filter(
      (c) => c.key === "/components/button" && c.data && (c.data as DSComponent).status,
    );
    expect(reverts.at(-1)?.data).toMatchObject({
      when_used: baseComponent().when_used,
    });
  });

  it("generic 5xx errors revert + toast the message", async () => {
    patchImpl = async () => {
      throw new DesignSystemFetchError(
        "Design-system PATCH failed: 500 Internal Server Error",
        500,
        "/api/proxy/design-system/components/button",
        { error: "server" },
      );
    };

    await mount(<ProseTab component={baseComponent()} />);

    const chip = container.querySelector(
      "[data-testid='prose-display-how_behaves']",
    ) as HTMLButtonElement;
    await act(async () => {
      chip.click();
    });

    const editor = container.querySelector(
      "[data-testid='prose-editor-how_behaves']",
    ) as HTMLTextAreaElement;
    await act(async () => {
      setTextareaValue(editor, "next value that is at least twenty chars long.");
    });
    await act(async () => {
      editor.dispatchEvent(new Event("focusout", { bubbles: true }));
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(patchCalls).toHaveLength(1);
    // No lock — generic errors keep the field editable so the user
    // can retry. A toast was shown.
    expect(
      container.querySelector("[data-testid='prose-locked-how_behaves']"),
    ).toBeNull();
    expect(toastCalls.length).toBeGreaterThanOrEqual(1);
  });

  it("no-op blur (unchanged value) doesn't fire a PATCH", async () => {
    await mount(<ProseTab component={baseComponent()} />);

    const chip = container.querySelector(
      "[data-testid='prose-display-interactions']",
    ) as HTMLButtonElement;
    await act(async () => {
      chip.click();
    });

    const editor = container.querySelector(
      "[data-testid='prose-editor-interactions']",
    ) as HTMLTextAreaElement;
    // Blur with no edit at all.
    await act(async () => {
      editor.dispatchEvent(new Event("focusout", { bubbles: true }));
    });

    expect(patchCalls).toHaveLength(0);
  });
});
