/**
 * Component tests for <CodeResourceTab> (NEURA-544).
 *
 * Covers the three read-only variants:
 *   - story  : empty-state when the .stories.tsx file doesn't exist.
 *   - schema : verbatim JSON of the schema-row payload.
 *   - tokens : "drag a token" empty-state when no bindings exist.
 *
 * The CodeMirror editor and the existing <CodeTab> are mocked at the
 * import boundary so the tests stay framework-light (happy-dom +
 * react-dom/client + manual act calls, matching the rest of the
 * frontend test suite).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

// ---------- Mock the data hooks ----------

let mockStories: {
  data: { path: string; language: "tsx"; source: string; exists: boolean } | undefined;
  isLoading: boolean;
} = {
  data: undefined,
  isLoading: false,
};

let mockSchema: {
  data:
    | {
        kind: "component";
        row: Record<string, unknown>;
        columns: Array<{
          name: string;
          type: string;
          nullable: boolean;
          is_jsonb: boolean;
          fk_to: string | null;
        }>;
        updated_at: string | null;
        version: number | null;
      }
    | undefined;
  isLoading: boolean;
} = { data: undefined, isLoading: false };

let mockTokens: {
  data:
    | Array<{
        binding: {
          component_id: string;
          token_id: string;
          token_family: string;
          token_name: string;
          prop_name: string;
          created_at: string;
        };
        token: {
          id: string;
          family: string;
          name: string;
          value: Record<string, unknown>;
          status: string;
          version: number;
          description: null;
          usage_notes: null;
          alias_of: null;
          canonical_prototype_id: null;
          created_at: null;
          updated_at: null;
        } | null;
      }>
    | undefined;
  isLoading: boolean;
} = { data: undefined, isLoading: false };

vi.mock("@/lib/design-system/code-views", () => ({
  useComponentStories: () => ({ ...mockStories, mutate: vi.fn() }),
  useSchemaRow: () => ({ ...mockSchema, mutate: vi.fn() }),
  useTokenValuesForComponent: () => ({ ...mockTokens, mutate: vi.fn() }),
  useToken: () => ({ data: undefined, isLoading: false, mutate: vi.fn() }),
}));

// CodeMirror — render the value as a <pre> so JSON content shows up in
// the rendered DOM verbatim.
vi.mock(
  "@/components/design-system/inspector/code-editor/code-mirror-editor",
  () => ({
    CodeMirrorEditor: (props: {
      value: string;
      language: string;
      readOnly?: boolean;
      "data-testid"?: string;
    }) => (
      <pre
        data-testid={props["data-testid"] ?? "code-mirror-editor"}
        data-language={props.language}
        data-readonly={props.readOnly ? "true" : "false"}
      >
        {props.value}
      </pre>
    ),
  }),
);

// CodeTab — render a stub so the jsx branch tests don't have to mount
// the full editor surface.
vi.mock("@/components/design-system/inspector/code-tab", () => ({
  CodeTab: (props: { kind: string; slug: string }) => (
    <div
      data-testid="code-tab-stub"
      data-kind={props.kind}
      data-slug={props.slug}
    />
  ),
}));

import { CodeResourceTab } from "../code-resource-tab";

// ---------- Test harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement) {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  mockStories = { data: undefined, isLoading: false };
  mockSchema = { data: undefined, isLoading: false };
  mockTokens = { data: undefined, isLoading: false };
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

describe("<CodeResourceTab>", () => {
  it("renders the story empty-state when the file doesn't exist", async () => {
    mockStories = {
      data: {
        path: "ui/Button/Button.stories.tsx",
        language: "tsx",
        source: "",
        exists: false,
      },
      isLoading: false,
    };

    await mount(<CodeResourceTab componentSlug="button" language="story" />);

    const empty = container.querySelector(
      "[data-testid='code-resource-story-empty']",
    );
    expect(empty).not.toBeNull();
    expect(empty?.textContent).toContain("ui/Button/Button.stories.tsx");
    expect(empty?.textContent?.toLowerCase()).toContain(".stories.tsx");
  });

  it("renders the schema row JSON verbatim", async () => {
    mockSchema = {
      data: {
        kind: "component",
        row: {
          id: "comp-1",
          slug: "button",
          name: "Button",
        },
        columns: [
          { name: "id", type: "uuid", nullable: false, is_jsonb: false, fk_to: null },
          {
            name: "slug",
            type: "text",
            nullable: false,
            is_jsonb: false,
            fk_to: null,
          },
        ],
        updated_at: "2026-05-01T00:00:00Z",
        version: 1,
      },
      isLoading: false,
    };

    await mount(<CodeResourceTab componentSlug="button" language="schema" />);

    const editor = container.querySelector(
      "[data-testid='code-resource-editor-schema']",
    );
    expect(editor).not.toBeNull();
    // The pretty-printed JSON should appear verbatim inside the editor.
    const text = editor?.textContent ?? "";
    expect(text).toContain('"id"');
    expect(text).toContain('"comp-1"');
    expect(text).toContain('"slug"');
    expect(text).toContain('"button"');
    expect(text).toContain('"name"');
    expect(text).toContain('"Button"');

    // The columns legend renders the column count.
    const legendToggle = container.querySelector(
      "[data-testid='code-resource-columns-toggle']",
    );
    expect(legendToggle?.textContent).toContain("2 columns");
  });

  it("renders the tokens empty-state with the drag-binding hint", async () => {
    mockTokens = { data: [], isLoading: false };

    await mount(<CodeResourceTab componentSlug="button" language="tokens" />);

    const empty = container.querySelector(
      "[data-testid='code-resource-tokens-empty']",
    );
    expect(empty).not.toBeNull();
    expect(empty?.textContent?.toLowerCase()).toContain("drag a token");
  });

  it("delegates jsx to the existing <CodeTab>", async () => {
    await mount(<CodeResourceTab componentSlug="button" language="jsx" />);
    const stub = container.querySelector("[data-testid='code-tab-stub']");
    expect(stub).not.toBeNull();
    expect(stub?.getAttribute("data-slug")).toBe("button");
    expect(stub?.getAttribute("data-kind")).toBe("component");
  });
});
