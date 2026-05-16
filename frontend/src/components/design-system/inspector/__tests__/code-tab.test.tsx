/**
 * Component test for <CodeTab> (Phase 4 → upgraded in Phase 7).
 *
 * Verifies the empty state, the single-row view path, the language
 * switch, version history selection, save-flow PUT body, the 403
 * "shared-token" auth surface, and the new Phase 7 editing surface
 * (CodeMirror editor + Sandpack preview + structured props panel).
 *
 * Heavy modules are mocked at the import boundary so the tests run
 * under happy-dom without spinning up an iframe / actual CodeMirror
 * editor / SWR.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  BlockCode,
  BlockCodeKind,
  BlockCodeLanguage,
  DSComponent,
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
let mockComponent: DSComponent | undefined = undefined;
let mockTokens: Array<{
  id: string;
  family: string;
  name: string;
  value: unknown;
  status: string;
  version: number;
  description: null;
  usage_notes: null;
  alias_of: null;
  canonical_prototype_id: null;
  created_at: null;
  updated_at: null;
}> = [];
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

// Block-code data layer.
vi.mock("@/lib/design-system/block-code", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/block-code")
  >("@/lib/design-system/block-code");
  return {
    ...actual,
    useBlockCode: () => ({
      data: mockListError !== null ? undefined : mockCurrent,
      isLoading: false,
      error: mockListError || undefined,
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

// Generic design-system hooks (useComponent for props panel, useTokensByFamily for color picker).
vi.mock("@/lib/design-system/hooks", () => ({
  useComponent: () => ({
    data: mockComponent,
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
  useTokensByFamily: () => ({
    data: mockTokens,
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
}));

// SWR ``mutate`` from useSWRConfig.
vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

// Toast provider isn't mounted in tests.
vi.mock("../toast", () => ({
  useInspectorToast: () => ({ showToast: vi.fn() }),
  InspectorToastProvider: ({ children }: { children: React.ReactNode }) =>
    children,
}));

// CodeMirror is heavy + DOM-hostile in happy-dom — swap it for a plain
// textarea so existing tests can still drive ``value`` via the native
// setter. Maps onto the same data-testid the real wrapper uses so the
// rest of the test surface stays untouched.
vi.mock("../code-editor/code-mirror-editor", () => ({
  CodeMirrorEditor: (props: {
    value: string;
    onChange?: (next: string) => void;
    language: string;
    readOnly?: boolean;
    "data-testid"?: string;
  }) => {
    const testid = props["data-testid"] ?? "code-mirror-editor";
    if (props.readOnly) {
      return (
        <pre
          data-testid={testid}
          data-language={props.language}
          data-readonly="true"
        >
          {props.value}
        </pre>
      );
    }
    return (
      <textarea
        data-testid={testid}
        data-language={props.language}
        value={props.value}
        onChange={(e) => props.onChange?.(e.target.value)}
      />
    );
  },
}));

// Live preview — render a stub div so tests can assert it renders and
// observe the props payload without spinning up Sandpack.
const livePreviewCalls: Array<{
  code: string;
  language: string;
  props: Record<string, unknown> | undefined;
}> = [];
vi.mock("../code-editor/live-preview", () => ({
  LivePreview: (props: {
    code: string;
    language: string;
    props?: Record<string, unknown>;
  }) => {
    livePreviewCalls.push({
      code: props.code,
      language: props.language,
      props: props.props,
    });
    return (
      <div
        data-testid={`live-preview-${props.language}`}
        data-props={JSON.stringify(props.props ?? {})}
      >
        preview
      </div>
    );
  },
}));

import { CodeTab } from "../code-tab";
import { TokenColorPicker } from "../code-editor/token-color-picker";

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

function makeComponent(overrides: Partial<DSComponent> = {}): DSComponent {
  return {
    id: "comp-1",
    slug: "button",
    name: "Button",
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

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  saveCalls.length = 0;
  mockCurrent = [];
  mockHistory = [];
  mockListError = null;
  mockComponent = undefined;
  mockTokens = [];
  livePreviewCalls.length = 0;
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
    expect(container.querySelector("[data-testid='code-empty']")).toBeNull();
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

  // ---------- Phase 7 — Editor / Preview / Props ----------

  it("renders the CodeMirror editor when the block has react_tsx code", async () => {
    mockCurrent = [makeRow({ source: "const X = 1;" })];
    mockHistory = [makeRow({ source: "const X = 1;" })];

    await mount(<CodeTab kind="component" slug="button" />);

    const viewer = container.querySelector(
      "[data-testid='code-viewer']",
    ) as HTMLElement | null;
    expect(viewer).not.toBeNull();
    expect(viewer!.getAttribute("data-language")).toBe("react_tsx");
    expect(viewer!.getAttribute("data-readonly")).toBe("true");
  });

  it("renders the live preview surface when language is react_tsx", async () => {
    mockCurrent = [makeRow({ source: "export default function App(){return <div>hi</div>;}" })];
    mockHistory = [makeRow()];

    await mount(<CodeTab kind="component" slug="button" />);

    const preview = container.querySelector(
      "[data-testid='live-preview-react_tsx']",
    );
    expect(preview).not.toBeNull();
  });

  it("hides the props panel when the component has no props_schema", async () => {
    mockCurrent = [makeRow()];
    mockHistory = [makeRow()];
    mockComponent = makeComponent({ props_schema: null });

    await mount(<CodeTab kind="component" slug="button" />);

    expect(container.querySelector("[data-testid='props-panel']")).toBeNull();
  });

  it("renders the props panel when the component exposes props_schema", async () => {
    mockCurrent = [makeRow()];
    mockHistory = [makeRow()];
    mockComponent = makeComponent({
      props_schema: {
        label: { type: "string", description: "Visible text" },
        disabled: { type: "boolean" },
        variant: { type: "string", enum: ["primary", "ghost", "destructive"] },
      } as Record<string, unknown>,
      default_props: { label: "Click me", disabled: false } as Record<
        string,
        unknown
      >,
    });

    await mount(<CodeTab kind="component" slug="button" />);

    const panel = container.querySelector("[data-testid='props-panel']");
    expect(panel).not.toBeNull();

    // Inferred control types.
    expect(
      container.querySelector("[data-testid='prop-label-text']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prop-disabled-checkbox']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prop-variant-select']"),
    ).not.toBeNull();

    // Copy-as-JSX button is present.
    expect(
      container.querySelector("[data-testid='props-panel-copy-jsx']"),
    ).not.toBeNull();
  });

  it("propagates prop changes into the live-preview props payload", async () => {
    mockCurrent = [makeRow()];
    mockHistory = [makeRow()];
    mockComponent = makeComponent({
      props_schema: {
        label: { type: "string" },
      } as Record<string, unknown>,
      default_props: { label: "Hello" } as Record<string, unknown>,
    });

    await mount(<CodeTab kind="component" slug="button" />);

    // The live preview started with the default props.
    const firstCall = livePreviewCalls[livePreviewCalls.length - 1];
    expect(firstCall.props).toEqual({ label: "Hello" });

    const labelInput = container.querySelector(
      "[data-testid='prop-label-text']",
    ) as HTMLInputElement;
    expect(labelInput).not.toBeNull();

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(labelInput, "Updated");
      labelInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const latest = livePreviewCalls[livePreviewCalls.length - 1];
    expect(latest.props).toEqual({ label: "Updated" });
  });
});

// ---------- TokenColorPicker ----------

describe("<TokenColorPicker>", () => {
  it("lists color tokens grouped by name prefix", async () => {
    mockTokens = [
      {
        id: "1",
        family: "color",
        name: "primary-500",
        value: "#4f46e5",
        status: "approved",
        version: 1,
        description: null,
        usage_notes: null,
        alias_of: null,
        canonical_prototype_id: null,
        created_at: null,
        updated_at: null,
      },
      {
        id: "2",
        family: "color",
        name: "primary-700",
        value: "#3730a3",
        status: "approved",
        version: 1,
        description: null,
        usage_notes: null,
        alias_of: null,
        canonical_prototype_id: null,
        created_at: null,
        updated_at: null,
      },
      {
        id: "3",
        family: "color",
        name: "neutral-100",
        value: { value: "#f5f5f5" },
        status: "approved",
        version: 1,
        description: null,
        usage_notes: null,
        alias_of: null,
        canonical_prototype_id: null,
        created_at: null,
        updated_at: null,
      },
    ];

    const onChange = vi.fn();
    await mount(<TokenColorPicker value="" onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-color-picker-trigger']",
    ) as HTMLButtonElement;
    expect(trigger).not.toBeNull();

    await act(async () => {
      trigger.click();
    });

    expect(
      container.querySelector("[data-testid='token-color-picker-popover']"),
    ).not.toBeNull();

    // Groups are derived from the prefix before the first dash.
    expect(
      container.querySelector("[data-testid='token-color-group-primary']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='token-color-group-neutral']"),
    ).not.toBeNull();

    const swatch = container.querySelector(
      "[data-testid='token-color-swatch-primary-500']",
    ) as HTMLButtonElement;
    expect(swatch).not.toBeNull();
    await act(async () => {
      swatch.click();
    });

    expect(onChange).toHaveBeenCalledWith("#4f46e5");
  });
});
