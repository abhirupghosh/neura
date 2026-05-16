/**
 * Component tests for the Prose tab's status dropdown (Phase 10 / NEURA-521).
 *
 * Validates the read → write → optimistic-cache + revert behaviour
 * the four prose fields share. Status is its own surface because the
 * UX is a ``<select>`` (not an inline textarea) and the 403 path
 * locks to a static read-only chip, not a tooltip-wrapped textarea.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { BlockStatus, DSComponent } from "@/lib/design-system/types";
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
    when_used: "When the surface needs a tappable affordance.",
    how_behaves: "Renders a high-contrast box; emits click on press.",
    interactions: "Click, Enter, Space all fire the same handler.",
    information: "Pair primary with at most one secondary in the same row.",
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

async function changeStatus(next: BlockStatus): Promise<void> {
  const select = container.querySelector(
    "[data-testid='prose-status-select']",
  ) as HTMLSelectElement;
  await act(async () => {
    select.value = next;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  // Let the awaited PATCH resolve.
  await act(async () => {
    await Promise.resolve();
  });
}

// ---------- Tests ----------

describe("Prose status dropdown", () => {
  it("renders the dropdown with the current status preselected", async () => {
    await mount(<ProseTab component={baseComponent({ status: "proposed" })} />);

    const select = container.querySelector(
      "[data-testid='prose-status-select']",
    ) as HTMLSelectElement;
    expect(select).not.toBeNull();
    expect(select.value).toBe("proposed");
  });

  it("changing the value PATCHes the block with the new status", async () => {
    await mount(<ProseTab component={baseComponent({ status: "draft" })} />);

    await changeStatus("approved");

    expect(patchCalls).toHaveLength(1);
    expect(patchCalls[0]).toEqual({
      kind: "component",
      slug: "button",
      patch: { status: "approved" },
    });
    // Optimistic + server-row replacement.
    const cacheWrites = mutateCalls.filter(
      (c) => c.key === "/components/button",
    );
    expect(cacheWrites.length).toBeGreaterThanOrEqual(2);
    // ``/full`` revalidation also fires so the Revisions tab refreshes.
    expect(
      mutateCalls.some((c) => c.key === "/components/button/full"),
    ).toBe(true);
  });

  it("selecting the same value is a no-op (no PATCH)", async () => {
    await mount(<ProseTab component={baseComponent({ status: "draft" })} />);

    await changeStatus("draft");
    expect(patchCalls).toHaveLength(0);
  });

  it("403 locks the dropdown to a read-only chip", async () => {
    patchImpl = async () => {
      throw new DesignSystemFetchError(
        "Design-system PATCH failed: 403 Forbidden",
        403,
        "/api/proxy/design-system/components/button",
        { error: "per_user_required" },
      );
    };

    await mount(<ProseTab component={baseComponent({ status: "draft" })} />);

    await changeStatus("approved");

    expect(
      container.querySelector("[data-testid='prose-status-locked']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prose-status-select']"),
    ).toBeNull();
    expect(toastCalls.some((t) => t.msg === "Sign in to change status")).toBe(
      true,
    );
  });

  it("generic 422 reverts cache + toasts but keeps dropdown editable", async () => {
    patchImpl = async () => {
      throw new DesignSystemFetchError(
        "Design-system PATCH failed: 422 Unprocessable Entity",
        422,
        "/api/proxy/design-system/components/button",
        { error: "invalid_transition" },
      );
    };

    await mount(<ProseTab component={baseComponent({ status: "draft" })} />);

    await changeStatus("rejected");

    expect(patchCalls).toHaveLength(1);
    // Still editable.
    expect(
      container.querySelector("[data-testid='prose-status-select']"),
    ).not.toBeNull();
    expect(toastCalls.length).toBeGreaterThanOrEqual(1);
    // The latest cache write reverts to the original status.
    const reverts = mutateCalls.filter(
      (c) => c.key === "/components/button" && c.data,
    );
    expect(reverts.at(-1)?.data).toMatchObject({ status: "draft" });
  });
});
