/**
 * Component test for `<SlugHeader>` Storybook integration (NEURA-547).
 *
 * Verifies the NEURA-547 contract for the slug-header's Open-in-Storybook
 * affordances:
 *   - When `resolveStoryId` resolves, the primary button is enabled
 *     and dispatches a `kind: "storybook"` tab into the inspector
 *     workspace store with the correct shape.
 *   - When `resolveStoryId` returns null (no `storybook_ref`, no
 *     `component_path`), the primary button renders disabled with the
 *     correct tooltip and the Chromatic anchor is suppressed.
 *
 * The workbench tab store is exposed via `__workbenchTabsStore` for
 * direct snapshotting — we don't need to mock it.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { DSComponent } from "@/lib/design-system/types";
import { __workbenchTabsStore } from "@/lib/design-system/workbench-tabs";

// ---------- Mocks ----------

let mockStorybookUrl: string | null = "https://chromatic.example.com";

vi.mock("@/lib/design-system/hooks", () => ({
  useDesignSystemConfig: () => ({
    data: { storybook_url: mockStorybookUrl },
    error: null,
    isLoading: false,
  }),
}));

// next/link is a pain to render in happy-dom without a router; the
// real component only uses it for the "Index" back-link which is
// irrelevant to these tests.
vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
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

describe("<SlugHeader> Storybook affordances", () => {
  beforeEach(() => {
    mockStorybookUrl = "https://chromatic.example.com";
    // Reset the workbench store so prior tests don't leak tabs.
    __workbenchTabsStore.closeAll("inspector");
  });

  afterEach(() => {
    vi.resetModules();
    __workbenchTabsStore.closeAll("inspector");
  });

  it("dispatches a Storybook tab when the primary button is clicked", async () => {
    const { SlugHeader } = await import("../slug-header");
    const component = makeComponent({
      slug: "ui-button",
      name: "UI Button",
      storybook_ref: "ui-button--primary",
    });
    const { container, root } = await render(
      <SlugHeader component={component} slug="ui-button" />,
    );

    const btn = container.querySelector(
      '[data-testid="slug-header-storybook"]',
    ) as HTMLButtonElement | null;
    expect(btn).not.toBeNull();
    expect(btn?.disabled).toBe(false);

    await act(async () => {
      btn!.click();
    });

    const snapshot = __workbenchTabsStore.getWorkspace("inspector");
    expect(snapshot.tabs).toHaveLength(1);
    expect(snapshot.tabs[0]).toMatchObject({
      kind: "storybook",
      key: "sb:ui-button",
      label: "UI Button · Storybook",
      componentSlug: "ui-button",
    });
    expect(snapshot.activeKey).toBe("sb:ui-button");

    await unmount(root, container);
  });

  it("exposes the Chromatic anchor with the canonical href", async () => {
    const { SlugHeader } = await import("../slug-header");
    const component = makeComponent({
      slug: "ui-button",
      name: "UI Button",
      storybook_ref: "ui-button--primary",
    });
    const { container, root } = await render(
      <SlugHeader component={component} slug="ui-button" />,
    );

    const anchor = container.querySelector(
      'a[data-testid="slug-header-chromatic"]',
    ) as HTMLAnchorElement | null;
    expect(anchor).not.toBeNull();
    expect(anchor?.getAttribute("href")).toBe(
      "https://chromatic.example.com/?path=/story/ui-button--primary",
    );
    expect(anchor?.getAttribute("target")).toBe("_blank");
    expect(anchor?.getAttribute("rel")).toBe("noopener noreferrer");
    await unmount(root, container);
  });

  it("disables the primary button when no story id resolves", async () => {
    const { SlugHeader } = await import("../slug-header");
    const component = makeComponent({
      slug: "mystery",
      name: "Mystery",
      storybook_ref: null,
      component_path: null,
    });
    const { container, root } = await render(
      <SlugHeader component={component} slug="mystery" />,
    );

    const btn = container.querySelector(
      '[data-testid="slug-header-storybook"]',
    ) as HTMLButtonElement | null;
    expect(btn).not.toBeNull();
    expect(btn?.disabled).toBe(true);
    expect(btn?.getAttribute("title")).toMatch(
      /No story id available — set component\.storybook_ref/,
    );

    // Clicking the disabled button must not dispatch a tab.
    await act(async () => {
      btn!.click();
    });
    expect(__workbenchTabsStore.getWorkspace("inspector").tabs).toHaveLength(0);

    // No Chromatic anchor when there's no story id either.
    expect(
      container.querySelector('a[data-testid="slug-header-chromatic"]'),
    ).toBeNull();

    await unmount(root, container);
  });

  it("suppresses the Chromatic anchor when storybook_url is unset", async () => {
    mockStorybookUrl = null;
    const { SlugHeader } = await import("../slug-header");
    const component = makeComponent({
      slug: "ui-button",
      name: "UI Button",
      storybook_ref: "ui-button--primary",
    });
    const { container, root } = await render(
      <SlugHeader component={component} slug="ui-button" />,
    );

    // Primary button stays enabled (story id resolves) but the
    // Chromatic external pop-out needs the base URL.
    const btn = container.querySelector(
      '[data-testid="slug-header-storybook"]',
    ) as HTMLButtonElement | null;
    expect(btn?.disabled).toBe(false);
    expect(
      container.querySelector('a[data-testid="slug-header-chromatic"]'),
    ).toBeNull();

    await unmount(root, container);
  });
});
