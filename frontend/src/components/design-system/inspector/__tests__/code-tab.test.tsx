/**
 * Component test for <CodeTab> (Phase 4 of the designer-IDE work).
 *
 * Verifies the empty state, the single-row view path, the language
 * switch, version history selection, save-flow PUT body, and the 403
 * "shared-token" auth surface. Mocks the data layer at the
 * ``@/lib/design-system/block-code`` module boundary so we don't have
 * to stand up SWR or a fetch shim.
 *
 * Uses the same ``createRoot`` + ``act`` pattern as the PR-companion
 * tests — no React Testing Library in this repo (yet).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  BlockCode,
  BlockCodeKind,
  BlockCodeLanguage,
} from "@/lib/design-system/types";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";

// ---------- Module-level mock state ----------

interface SaveCall {
  kind: BlockCodeKind;
  slug: string;
  language: BlockCodeLanguage;
  body: { source: string; status?: string };
}

const saveCalls: SaveCall[] = [];
let mockCurrent: BlockCode[] = [];
let mockHistory: BlockCode[] = [];
let mockListError: Error | null = null;
let saveImpl: (
  kind: BlockCodeKind,
  slug: string,
  language: BlockCodeLanguage,
  body: { source: string; status?: string },
) => Promise<BlockCode> = async (kind, _slug, language, body) => ({
  id: "new-id",
  target_kind: kind,
  target_id: "tgt",
  language,
  source: body.source,
  version: 2,
  is_current: true,
  status: (body.status as BlockCode["status"]) ?? "draft",
  parent_id: null,
  created_by: "test@abhirupghosh.com",
  created_at: new Date().toISOString(),
});

// Pull the symbols from the real module so we can reference its key
// shapes; replace the data-loading helpers with vi.fn implementations.
vi.mock("@/lib/design-system/block-code", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/block-code")
  >("@/lib/design-system/block-code");
  return {
    ...actual,
    useBlockCode: () => ({
      data: mockListError ? undefined : mockCurrent,
      isLoading: false,
      error: mockListError ?? undefined,
      mutate: vi.fn(),
    }),
    useBlockCodeHistory: () => ({
      data: mockHistory,
      isLoading: false,
      error: undefined,
      mutate: vi.fn(),
    }),
    saveBlockCode: (
      kind: BlockCodeKind,
      slug: string,
      language: BlockCodeLanguage,
      body: { source: string; status?: string },
    ) => {
      saveCalls.push({ kind, slug, language, body });
      return saveImpl(kind, slug, language, body);
    },
  };
});

// SWR's ``useSWRConfig().mutate`` — return a no-op so the component
// can call it without exploding.
vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

// Toast provider isn't mounted in tests — the fallback in toast.tsx
// already logs to console, but we silence it through a direct mock so
// the test output stays clean.
vi.mock("../toast", () => ({
  useInspectorToast: () => ({ showToast: vi.fn() }),
  InspectorToastProvider: ({ children }: { children: React.ReactNode }) =>
    children,
}));

import { CodeTab } from "../code-tab";

// ---------- Test harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function makeRow(overrides: Partial<BlockCode> = {}): BlockCode {
  return {
    id: "row-1",
    target_kind: "component",
    target_id: "tgt-1",
    language: "react_tsx",
    source: "export const Hello = () => <div>hi</div>;\n",
    version: 1,
    is_current: true,
    status: "draft",
    parent_id: null,
    created_by: "abhirup@abhirupghosh.com",
    created_at: "2026-05-16T10:00:00Z",
    ...overrides,
  };
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  saveCalls.length = 0;
  mockCurrent = [];
  mockHistory = [];
  mockListError = null;
  saveImpl = async (kind, _slug, language, body) => ({
    id: "new-id",
    target_kind: kind,
    target_id: "tgt",
    language,
    source: body.source,
    version: 2,
    is_current: true,
    status: (body.status as BlockCode["status"]) ?? "draft",
    parent_id: null,
    created_by: "test@abhirupghosh.com",
    created_at: new Date().toISOString(),
  });
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

// ---------- Tests ----------

describe("<CodeTab>", () => {
  it("renders the empty state when no code exists for the language", async () => {
    mockCurrent = [];
    mockHistory = [];

    await mount(<CodeTab kind="component" slug="button" />);

    expect(container.querySelector("[data-testid='code-empty']")).not.toBeNull();
    expect(
      container.querySelector("[data-testid='code-empty-add']"),
    ).not.toBeNull();
    expect(container.querySelector("[data-testid='code-viewer']")).toBeNull();
  });

  it("renders the source in a read-only viewer when one current row exists", async () => {
    const row = makeRow({ source: "const X = 42;\n" });
    mockCurrent = [row];
    mockHistory = [row];

    await mount(<CodeTab kind="component" slug="button" />);

    const viewer = container.querySelector(
      "[data-testid='code-viewer']",
    ) as HTMLElement | null;
    expect(viewer).not.toBeNull();
    expect(viewer!.textContent).toContain("const X = 42;");
    // Empty state should NOT be visible when we have a row.
    expect(container.querySelector("[data-testid='code-empty']")).toBeNull();
    // History banner should be hidden when viewing the current version.
    expect(
      container.querySelector("[data-testid='code-history-banner']"),
    ).toBeNull();
  });

  it("language selector switches between languages and snaps the viewer source", async () => {
    const tsx = makeRow({ id: "tsx", language: "react_tsx", source: "TSX" });
    const css = makeRow({
      id: "css",
      language: "css",
      source: "/* css */",
      version: 1,
    });
    mockCurrent = [tsx, css];
    mockHistory = [tsx];

    await mount(<CodeTab kind="component" slug="button" />);
    const viewer = () =>
      container.querySelector("[data-testid='code-viewer']") as HTMLElement;

    expect(viewer().textContent).toContain("TSX");

    // Flip the language → history hook would re-fire; the current row for
    // the new language is the css row, so the viewer should render "css".
    const langSelect = container.querySelector(
      "[data-testid='code-language-select']",
    ) as HTMLSelectElement;
    await act(async () => {
      langSelect.value = "css";
      langSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });

    expect(viewer().textContent).toContain("/* css */");
  });

  it("version dropdown swaps the active row and surfaces the history banner", async () => {
    const v2 = makeRow({
      id: "v2",
      version: 2,
      is_current: true,
      source: "v2 source",
    });
    const v1 = makeRow({
      id: "v1",
      version: 1,
      is_current: false,
      source: "v1 source",
      created_at: "2026-05-01T10:00:00Z",
    });
    mockCurrent = [v2];
    mockHistory = [v2, v1];

    await mount(<CodeTab kind="component" slug="button" />);

    const versionSelect = container.querySelector(
      "[data-testid='code-version-select']",
    ) as HTMLSelectElement;
    expect(versionSelect).not.toBeNull();

    await act(async () => {
      versionSelect.value = "v1";
      versionSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });

    const banner = container.querySelector("[data-testid='code-history-banner']");
    expect(banner).not.toBeNull();
    const viewer = container.querySelector(
      "[data-testid='code-viewer']",
    ) as HTMLElement;
    expect(viewer.textContent).toContain("v1 source");
    // Restore button is available on the history banner.
    expect(
      container.querySelector("[data-testid='code-restore']"),
    ).not.toBeNull();
  });

  it("save flow calls saveBlockCode with the correct body", async () => {
    mockCurrent = [makeRow({ source: "old" })];
    mockHistory = [makeRow({ source: "old" })];

    await mount(<CodeTab kind="component" slug="button" />);

    const toggle = container.querySelector(
      "[data-testid='code-edit-toggle']",
    ) as HTMLButtonElement;
    await act(async () => {
      toggle.click();
    });

    const editor = container.querySelector(
      "[data-testid='code-editor']",
    ) as HTMLTextAreaElement;
    await act(async () => {
      // Native setter to push value through React-controlled textarea.
      const setter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      setter?.call(editor, "next-source");
      editor.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const statusSelect = container.querySelector(
      "[data-testid='code-status-select']",
    ) as HTMLSelectElement;
    await act(async () => {
      statusSelect.value = "proposed";
      statusSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });

    const save = container.querySelector(
      "[data-testid='code-save']",
    ) as HTMLButtonElement;
    await act(async () => {
      save.click();
    });

    expect(saveCalls).toHaveLength(1);
    expect(saveCalls[0]).toEqual({
      kind: "component",
      slug: "button",
      language: "react_tsx",
      body: { source: "next-source", status: "proposed" },
    });
  });

  it("renders the per-user auth message on a 403 save response", async () => {
    mockCurrent = [makeRow()];
    mockHistory = [makeRow()];
    saveImpl = async () => {
      throw new DesignSystemFetchError(
        "Design-system PUT failed: 403 Forbidden",
        403,
        "/api/proxy/design-system/components/button/code/react_tsx",
        { error: "per_user_required" },
      );
    };

    await mount(<CodeTab kind="component" slug="button" />);

    const toggle = container.querySelector(
      "[data-testid='code-edit-toggle']",
    ) as HTMLButtonElement;
    await act(async () => {
      toggle.click();
    });

    const editor = container.querySelector(
      "[data-testid='code-editor']",
    ) as HTMLTextAreaElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      setter?.call(editor, "x");
      editor.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const save = container.querySelector(
      "[data-testid='code-save']",
    ) as HTMLButtonElement;
    await act(async () => {
      save.click();
    });

    const err = container.querySelector(
      "[data-testid='code-save-error']",
    ) as HTMLElement | null;
    expect(err).not.toBeNull();
    expect(err!.textContent).toMatch(/per-user|sign in/i);
  });
});
