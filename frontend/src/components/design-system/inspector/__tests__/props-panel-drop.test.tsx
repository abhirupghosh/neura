/**
 * Component test for the drag-to-bind drop targets on <PropsPanel>
 * (NEURA-545 phase 3).
 *
 * Verifies:
 *   1. A prop row with ``componentSlug`` set carries
 *      ``data-drop-target="true"``; without a slug it doesn't.
 *   2. ``dragenter`` with a real TokenChip payload flips
 *      ``data-drop-active`` and shows the "drop to bind" hint.
 *   3. ``drop`` parses the payload and calls
 *      ``upsertComponentTokenBinding`` with (slug, propName, tokenId).
 *   4. ``drop`` with an unrelated payload is a no-op.
 *
 * Token pickers (TokenColorPicker etc.) and the SWR/toast surfaces are
 * mocked so the test focuses on the drop wiring.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { DesignSystemFetchError } from "@/lib/design-system/fetcher";

// ---------- Mocks ----------

const upsertCalls: Array<{ slug: string; prop: string; tokenId: string }> = [];
let upsertImpl: (
  slug: string,
  prop: string,
  tokenId: string,
) => Promise<unknown> = async (slug, prop, tokenId) => {
  upsertCalls.push({ slug, prop, tokenId });
  return null;
};

vi.mock("@/lib/design-system/tokens", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/tokens")
  >("@/lib/design-system/tokens");
  return {
    ...actual,
    upsertComponentTokenBinding: (
      slug: string,
      prop: string,
      tokenId: string,
    ) => upsertImpl(slug, prop, tokenId),
  };
});

const mutateMock = vi.fn().mockResolvedValue(undefined);
vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: mutateMock }),
  };
});

const toastCalls: Array<{ msg: string; tone?: string }> = [];
vi.mock("@/components/design-system/inspector/toast", () => ({
  InspectorToastProvider: ({ children }: { children: React.ReactNode }) =>
    children,
  useInspectorToast: () => ({
    showToast: (msg: string, tone?: string) => {
      toastCalls.push({ msg, tone });
    },
  }),
}));

// Color/typography pickers reach into useTokensByFamily — stub it cheaply.
vi.mock("@/lib/design-system/hooks", () => ({
  useTokensByFamily: () => ({
    data: [],
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
}));

import { PropsPanel } from "../code-editor/props-panel";
import { DESIGN_SYSTEM_DND_TYPE } from "../token-chip-dnd";

// ---------- DataTransfer stub ----------

function makeDataTransfer(payloadJson?: string): DataTransfer {
  const store = new Map<string, string>();
  const types: string[] = [];
  if (payloadJson) {
    store.set(DESIGN_SYSTEM_DND_TYPE, payloadJson);
    types.push(DESIGN_SYSTEM_DND_TYPE);
  }
  return {
    setData: (type: string, value: string) => {
      store.set(type, value);
      if (!types.includes(type)) types.push(type);
    },
    getData: (type: string) => store.get(type) ?? "",
    get types() {
      return types;
    },
    clearData: () => {
      store.clear();
      types.length = 0;
    },
    effectAllowed: "none",
    dropEffect: "none",
    files: [] as unknown as FileList,
    items: [] as unknown as DataTransferItemList,
  } as unknown as DataTransfer;
}

// ---------- DOM harness ----------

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
  upsertCalls.length = 0;
  toastCalls.length = 0;
  mutateMock.mockClear();
  upsertImpl = async (slug, prop, tokenId) => {
    upsertCalls.push({ slug, prop, tokenId });
    return null;
  };
});

afterEach(async () => {
  await unmount();
  container.remove();
  vi.restoreAllMocks();
});

// ---------- Tests ----------

describe("<PropsPanel> drop targets", () => {
  const propsSchema = {
    background: { type: "string" },
    label: { type: "string" },
  };

  it("only marks prop rows as drop targets when componentSlug is set", async () => {
    await mount(
      <PropsPanel
        propsSchema={propsSchema}
        value={{}}
        onChange={() => undefined}
      />,
    );
    const row = container.querySelector(
      "[data-testid='prop-background']",
    ) as HTMLElement;
    expect(row.getAttribute("data-drop-target")).toBeNull();

    await unmount();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);

    await mount(
      <PropsPanel
        propsSchema={propsSchema}
        value={{}}
        onChange={() => undefined}
        componentSlug="button"
      />,
    );
    const row2 = container.querySelector(
      "[data-testid='prop-background']",
    ) as HTMLElement;
    expect(row2.getAttribute("data-drop-target")).toBe("true");
  });

  it("dragenter with a token payload flips drop-active + shows the hint", async () => {
    await mount(
      <PropsPanel
        propsSchema={propsSchema}
        value={{}}
        onChange={() => undefined}
        componentSlug="button"
      />,
    );
    const row = container.querySelector(
      "[data-testid='prop-background']",
    ) as HTMLElement;
    const dt = makeDataTransfer(
      JSON.stringify({
        tokenId: "tok-1",
        family: "color",
        name: "primary-500",
      }),
    );
    const enter = new Event("dragenter", {
      bubbles: true,
      cancelable: true,
    });
    Object.defineProperty(enter, "dataTransfer", { value: dt });
    await act(async () => {
      row.dispatchEvent(enter);
    });
    expect(row.getAttribute("data-drop-active")).toBe("true");
    expect(
      container.querySelector("[data-testid='prop-background-drop-hint']"),
    ).not.toBeNull();
  });

  it("drop calls upsertComponentTokenBinding with the parsed payload", async () => {
    await mount(
      <PropsPanel
        propsSchema={propsSchema}
        value={{}}
        onChange={() => undefined}
        componentSlug="button"
      />,
    );
    const row = container.querySelector(
      "[data-testid='prop-background']",
    ) as HTMLElement;
    const dt = makeDataTransfer(
      JSON.stringify({
        tokenId: "tok-color-1",
        family: "color",
        name: "primary-500",
      }),
    );
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: dt });

    await act(async () => {
      row.dispatchEvent(drop);
    });
    // Allow the awaited mutation chain a tick to settle.
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(upsertCalls).toEqual([
      { slug: "button", prop: "background", tokenId: "tok-color-1" },
    ]);
    expect(mutateMock).toHaveBeenCalled();
    expect(
      toastCalls.some((t) => /Bound background → color/.test(t.msg)),
    ).toBe(true);
  });

  it("drop with an unrelated payload is a no-op", async () => {
    await mount(
      <PropsPanel
        propsSchema={propsSchema}
        value={{}}
        onChange={() => undefined}
        componentSlug="button"
      />,
    );
    const row = container.querySelector(
      "[data-testid='prop-background']",
    ) as HTMLElement;
    const dt = makeDataTransfer();
    dt.setData("text/plain", "hello world");
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: dt });
    await act(async () => {
      row.dispatchEvent(drop);
    });
    expect(upsertCalls).toEqual([]);
  });

  it("403 from the bind PUT surfaces the read-only toast", async () => {
    upsertImpl = async () => {
      throw new DesignSystemFetchError(
        "forbidden",
        403,
        "/components/button/tokens/background",
        { detail: "per_user_token_required" },
      );
    };
    await mount(
      <PropsPanel
        propsSchema={propsSchema}
        value={{}}
        onChange={() => undefined}
        componentSlug="button"
      />,
    );
    const row = container.querySelector(
      "[data-testid='prop-background']",
    ) as HTMLElement;
    const dt = makeDataTransfer(
      JSON.stringify({
        tokenId: "tok-color-1",
        family: "color",
        name: "primary-500",
      }),
    );
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: dt });
    await act(async () => {
      row.dispatchEvent(drop);
    });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(toastCalls.some((t) => /Sign in to bind/.test(t.msg))).toBe(true);
  });
});
