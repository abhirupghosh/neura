/**
 * Component tests for <TokensTab> bindings list + add-binding form
 * (NEURA-545).
 *
 * Verifies:
 *   1. Renders the bindings list with one row per backend binding.
 *   2. Unbind ✕ calls ``deleteComponentTokenBinding`` and re-mutates.
 *   3. The "Add binding" form submits ``upsertComponentTokenBinding``
 *      with the picked prop name + token id.
 *   4. A 403 from the backend surfaces the "Sign in to bind tokens"
 *      toast (read-only mode).
 *   5. A 404 from the backend surfaces "Token not found".
 *   6. Empty state renders when the backend returns ``[]``.
 *
 * SWR + tokens hooks are mocked at module boundary so the test owns
 * every fetch path without spinning up a real network or SWR provider.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { DSComponent, Token } from "@/lib/design-system/types";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import type { ComponentTokenBinding } from "@/lib/design-system/tokens";

// ---------- Module-level mock state ----------

let mockBindings: ComponentTokenBinding[] = [];
const mutateBindings = vi.fn(async () => undefined);

vi.mock("@/lib/design-system/tokens", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/tokens")
  >("@/lib/design-system/tokens");
  return {
    ...actual,
    useComponentTokenBindings: () => ({
      bindings: mockBindings,
      isLoading: false,
      error: null,
      mutate: mutateBindings,
    }),
    upsertComponentTokenBinding: (
      slug: string,
      prop: string,
      tokenId: string,
    ) => upsertImpl(slug, prop, tokenId),
    deleteComponentTokenBinding: (slug: string, prop: string) =>
      deleteImpl(slug, prop),
  };
});

const upsertCalls: Array<{ slug: string; prop: string; tokenId: string }> = [];
let upsertImpl: (
  slug: string,
  prop: string,
  tokenId: string,
) => Promise<ComponentTokenBinding> = async (slug, prop, tokenId) => {
  upsertCalls.push({ slug, prop, tokenId });
  return {
    component_id: "comp-1",
    token_id: tokenId,
    token_family: "color",
    token_name: "primary-500",
    prop_name: prop,
    created_at: new Date().toISOString(),
  };
};

const deleteCalls: Array<{ slug: string; prop: string }> = [];
let deleteImpl: (slug: string, prop: string) => Promise<void> = async (
  slug,
  prop,
) => {
  deleteCalls.push({ slug, prop });
};

const mockFamilies = ["color", "spacing"];
const mockTokensByFamily: Record<string, Token[]> = {
  color: [
    {
      id: "tok-color-1",
      family: "color",
      name: "primary-500",
      value: { value: "#ff00aa" },
      description: null,
      usage_notes: null,
      alias_of: null,
      canonical_prototype_id: null,
      status: "approved",
      version: 1,
      created_at: null,
      updated_at: null,
    },
  ],
  spacing: [
    {
      id: "tok-spacing-1",
      family: "spacing",
      name: "md",
      value: { value: "16px" },
      description: null,
      usage_notes: null,
      alias_of: null,
      canonical_prototype_id: null,
      status: "approved",
      version: 1,
      created_at: null,
      updated_at: null,
    },
  ],
};

vi.mock("@/lib/design-system/hooks", () => ({
  useTokenFamilies: () => ({
    data: mockFamilies,
    isLoading: false,
    error: undefined,
  }),
  useTokensByFamily: (family: string | null | undefined) => ({
    data: family ? mockTokensByFamily[family] ?? [] : [],
    isLoading: false,
    error: undefined,
  }),
}));

// useWorkbenchTabs — just stub ``open`` so click-to-navigate doesn't crash.
const openTabCalls: Array<unknown> = [];
vi.mock("@/lib/design-system/workbench-tabs", () => ({
  useWorkbenchTabs: () => ({
    tabs: [],
    activeKey: null,
    open: (tab: unknown) => openTabCalls.push(tab),
    close: vi.fn(),
    activate: vi.fn(),
    closeAll: vi.fn(),
  }),
}));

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

import { TokensTab } from "../tokens-tab";

// ---------- Helpers ----------

function makeComponent(overrides: Partial<DSComponent> = {}): DSComponent {
  return {
    id: "comp-1",
    slug: "button",
    name: "Button",
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "draft",
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    category: "action",
    tags: [],
    component_path: null,
    props_schema: { background: {}, padding: {} },
    default_props: null,
    storybook_ref: null,
    description: null,
    ...overrides,
  };
}

function makeBinding(
  overrides: Partial<ComponentTokenBinding> = {},
): ComponentTokenBinding {
  return {
    component_id: "comp-1",
    token_id: "tok-color-1",
    token_family: "color",
    token_name: "primary-500",
    prop_name: "background",
    created_at: new Date().toISOString(),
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

function setInputValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function setSelectValue(select: HTMLSelectElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLSelectElement.prototype,
    "value",
  )?.set;
  setter?.call(select, value);
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  mockBindings = [];
  upsertCalls.length = 0;
  deleteCalls.length = 0;
  openTabCalls.length = 0;
  toastCalls.length = 0;
  mutateBindings.mockClear();
  upsertImpl = async (slug, prop, tokenId) => {
    upsertCalls.push({ slug, prop, tokenId });
    return {
      component_id: "comp-1",
      token_id: tokenId,
      token_family: "color",
      token_name: "primary-500",
      prop_name: prop,
      created_at: new Date().toISOString(),
    };
  };
  deleteImpl = async (slug, prop) => {
    deleteCalls.push({ slug, prop });
  };
});

afterEach(async () => {
  await unmount();
  container.remove();
  vi.restoreAllMocks();
});

// ---------- Tests ----------

describe("<TokensTab> bindings", () => {
  it("renders the empty state when there are no bindings", async () => {
    mockBindings = [];
    await mount(<TokensTab component={makeComponent()} />);
    expect(
      container.querySelector("[data-testid='bindings-empty']"),
    ).not.toBeNull();
  });

  it("renders one row per backend binding with a chip and unbind ✕", async () => {
    mockBindings = [
      makeBinding({ prop_name: "background", token_name: "primary-500" }),
      makeBinding({
        prop_name: "padding",
        token_family: "spacing",
        token_name: "md",
        token_id: "tok-spacing-1",
      }),
    ];
    await mount(<TokensTab component={makeComponent()} />);
    expect(
      container.querySelector("[data-testid='binding-row-background']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='binding-row-padding']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='binding-unbind-background']"),
    ).not.toBeNull();
  });

  it("clicking unbind calls the delete endpoint with the prop name", async () => {
    mockBindings = [makeBinding({ prop_name: "background" })];
    await mount(<TokensTab component={makeComponent()} />);

    const btn = container.querySelector(
      "[data-testid='binding-unbind-background']",
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    expect(deleteCalls).toEqual([{ slug: "button", prop: "background" }]);
    expect(mutateBindings).toHaveBeenCalled();
  });

  it("403 from unbind surfaces the read-only toast", async () => {
    mockBindings = [makeBinding({ prop_name: "background" })];
    deleteImpl = async () => {
      throw new DesignSystemFetchError(
        "forbidden",
        403,
        "/components/button/tokens/background",
        { detail: "per_user_token_required" },
      );
    };
    await mount(<TokensTab component={makeComponent()} />);
    const btn = container.querySelector(
      "[data-testid='binding-unbind-background']",
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    expect(toastCalls.some((t) => /Sign in to bind/.test(t.msg))).toBe(true);
  });

  it("add-binding form submits with the picked prop and token id", async () => {
    mockBindings = [];
    await mount(<TokensTab component={makeComponent()} />);

    const propInput = container.querySelector(
      "[data-testid='add-binding-prop']",
    ) as HTMLInputElement;
    const familySelect = container.querySelector(
      "[data-testid='add-binding-family']",
    ) as HTMLSelectElement;

    await act(async () => {
      setInputValue(propInput, "background");
    });
    await act(async () => {
      setSelectValue(familySelect, "color");
    });

    const tokenSelect = container.querySelector(
      "[data-testid='add-binding-token']",
    ) as HTMLSelectElement;
    await act(async () => {
      setSelectValue(tokenSelect, "tok-color-1");
    });

    const submit = container.querySelector(
      "[data-testid='add-binding-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });

    expect(upsertCalls).toEqual([
      { slug: "button", prop: "background", tokenId: "tok-color-1" },
    ]);
    expect(mutateBindings).toHaveBeenCalled();
    expect(toastCalls.some((t) => /Bound background/.test(t.msg))).toBe(true);
  });

  it("404 from add-binding surfaces 'Token not found'", async () => {
    upsertImpl = async () => {
      throw new DesignSystemFetchError(
        "not found",
        404,
        "/components/button/tokens/background",
        { detail: "token not found: tok-color-1" },
      );
    };
    await mount(<TokensTab component={makeComponent()} />);
    const propInput = container.querySelector(
      "[data-testid='add-binding-prop']",
    ) as HTMLInputElement;
    const familySelect = container.querySelector(
      "[data-testid='add-binding-family']",
    ) as HTMLSelectElement;
    await act(async () => {
      setInputValue(propInput, "background");
    });
    await act(async () => {
      setSelectValue(familySelect, "color");
    });
    const tokenSelect = container.querySelector(
      "[data-testid='add-binding-token']",
    ) as HTMLSelectElement;
    await act(async () => {
      setSelectValue(tokenSelect, "tok-color-1");
    });
    const submit = container.querySelector(
      "[data-testid='add-binding-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });
    expect(toastCalls.some((t) => /Token not found/.test(t.msg))).toBe(true);
  });

  it("clicking a binding chip opens a workbench token tab", async () => {
    mockBindings = [
      makeBinding({
        prop_name: "background",
        token_family: "color",
        token_name: "primary-500",
      }),
    ];
    await mount(<TokensTab component={makeComponent()} />);
    const chip = container.querySelector(
      "[data-testid='token-chip-color-primary-500']",
    ) as HTMLElement;
    await act(async () => {
      chip.click();
    });
    expect(openTabCalls.length).toBe(1);
    expect(openTabCalls[0]).toMatchObject({
      kind: "token",
      key: "color:primary-500",
      family: "color",
      name: "primary-500",
    });
  });
});
