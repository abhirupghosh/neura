/**
 * Component test for `<StorybookResourceTab>` (NEURA-547).
 *
 * Verifies:
 *   - Loading state when the component fetch is pending.
 *   - Notice when the backend has no `storybook_url` configured.
 *   - Notice when no story id can be resolved.
 *   - Happy path: iframe src is the resolved Storybook URL.
 *   - Refresh button re-mounts the iframe (key changes).
 *   - "Open in Chromatic" anchor points at the canonical docs URL,
 *     opens in a new tab, and carries the noopener/noreferrer rel.
 *
 * SWR + the design-system hooks are mocked at the import boundary so
 * we never hit the network.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { DSComponent } from "@/lib/design-system/types";

// ---------- Module-level mock state ----------

let mockComponent: DSComponent | undefined = undefined;
let mockComponentLoading = false;
let mockComponentError: Error | null = null;
let mockStorybookUrl: string | null = "https://chromatic.example.com";

vi.mock("@/lib/design-system/hooks", () => ({
  useComponent: () => ({
    data: mockComponent,
    error: mockComponentError,
    isLoading: mockComponentLoading,
  }),
  useDesignSystemConfig: () => ({
    data: { storybook_url: mockStorybookUrl },
    error: null,
    isLoading: false,
  }),
}));

// ---------- Helpers ----------

function makeComponent(overrides: Partial<DSComponent>): DSComponent {
  return {
    id: "00000000-0000-0000-0000-000000000000",
    slug: "test-button",
    name: "Test Button",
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
    category: "ui" as DSComponent["category"],
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: null,
    ...overrides,
  };
}

async function render(node: React.ReactNode): Promise<{
  container: HTMLDivElement;
  root: Root;
}> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(node);
  });
  return { container, root };
}

async function unmount(root: Root, container: HTMLDivElement) {
  await act(async () => {
    root.unmount();
  });
  container.remove();
}

// ---------- Tests ----------

describe("<StorybookResourceTab>", () => {
  beforeEach(() => {
    mockComponent = makeComponent({
      slug: "ui-button",
      name: "UI Button",
      storybook_ref: "ui-button--primary",
    });
    mockComponentLoading = false;
    mockComponentError = null;
    mockStorybookUrl = "https://chromatic.example.com";
  });

  afterEach(() => {
    vi.resetModules();
  });

  it("renders the loading state while the component is pending", async () => {
    mockComponent = undefined;
    mockComponentLoading = true;
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    expect(container.textContent).toMatch(/Loading/);
    await unmount(root, container);
  });

  it("renders an error tile when the component fetch fails", async () => {
    mockComponent = undefined;
    mockComponentError = new Error("boom");
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    expect(container.textContent).toMatch(/Failed to load/);
    expect(container.textContent).toMatch(/boom/);
    await unmount(root, container);
  });

  it("renders a notice when storybook_url is missing", async () => {
    mockStorybookUrl = null;
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    expect(container.textContent).toMatch(/Storybook URL not configured/);
    expect(
      container.querySelector(
        '[data-testid="storybook-resource-tab-iframe"]',
      ),
    ).toBeNull();
    await unmount(root, container);
  });

  it("renders a notice when no story id resolves", async () => {
    mockComponent = makeComponent({
      slug: "x",
      name: "X",
      storybook_ref: null,
      component_path: null,
    });
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="x" />,
    );
    expect(container.textContent).toMatch(/No story id available/);
    expect(
      container.querySelector(
        '[data-testid="storybook-resource-tab-iframe"]',
      ),
    ).toBeNull();
    await unmount(root, container);
  });

  it("renders the iframe with the resolved Storybook URL", async () => {
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    const iframe = container.querySelector(
      '[data-testid="storybook-resource-tab-iframe"]',
    ) as HTMLIFrameElement | null;
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute("src")).toBe(
      "https://chromatic.example.com/iframe.html?id=ui-button--primary&viewMode=story",
    );
    await unmount(root, container);
  });

  it("renders the resolved story id in the toolbar", async () => {
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    const badge = container.querySelector(
      '[data-testid="storybook-resource-tab-story-id"]',
    );
    expect(badge?.textContent).toMatch(/ui-button--primary/);
    await unmount(root, container);
  });

  it("refresh button re-mounts the iframe (key changes)", async () => {
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    const refresh = container.querySelector(
      '[data-testid="storybook-resource-tab-refresh"]',
    ) as HTMLButtonElement | null;
    expect(refresh).not.toBeNull();

    const before = container.querySelector(
      '[data-testid="storybook-resource-tab-iframe"]',
    );
    await act(async () => {
      refresh!.click();
    });
    const after = container.querySelector(
      '[data-testid="storybook-resource-tab-iframe"]',
    );
    expect(after).not.toBeNull();
    // Same src, but React's reconciler should have swapped node identity
    // because we bumped the `key` prop.
    expect(after).not.toBe(before);
    expect(after?.getAttribute("src")).toBe(
      "https://chromatic.example.com/iframe.html?id=ui-button--primary&viewMode=story",
    );
    await unmount(root, container);
  });

  it("Open in Chromatic anchor uses the canonical /?path=/story/ URL", async () => {
    const { StorybookResourceTab } = await import("../storybook-resource-tab");
    const { container, root } = await render(
      <StorybookResourceTab componentSlug="ui-button" />,
    );
    // shadcn `<Button asChild>` merges its props onto the inner <a>,
    // so the data-testid lands directly on the anchor.
    const anchor = container.querySelector(
      'a[data-testid="storybook-resource-tab-chromatic"]',
    ) as HTMLAnchorElement | null;
    expect(anchor).not.toBeNull();
    expect(anchor?.getAttribute("href")).toBe(
      "https://chromatic.example.com/?path=/story/ui-button--primary",
    );
    expect(anchor?.getAttribute("target")).toBe("_blank");
    expect(anchor?.getAttribute("rel")).toBe("noopener noreferrer");
    await unmount(root, container);
  });
});
