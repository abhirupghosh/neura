/**
 * Sidebar component tests.
 *
 * Asserts the three things the spec calls out:
 *  - block name + slug copyable
 *  - status pill + version shown
 *  - prose summary cards are line-clamped (class assertion is enough —
 *    we don't try to measure pixel heights in jsdom)
 *  - "Full Inspector ▾" disclosure starts collapsed and expands on click
 */
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { SlimInspectorSidebar } from "../slim-inspector-sidebar";
import type { DSComponent } from "@/lib/design-system/types";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => {
    root.unmount();
  });
  document.body.removeChild(container);
});

function makeComponent(overrides: Partial<DSComponent> = {}): DSComponent {
  return {
    id: "cmp-1",
    slug: "button",
    name: "Button",
    category: "controls",
    status: "approved",
    version: 7,
    when_used: "Use anywhere the user needs to commit to an action.",
    how_behaves: "Renders an accessible <button> with a focus ring.",
    interactions: "Click, keyboard activation, hover ring.",
    information: "Variants: default, ghost, destructive.",
    storybook_ref: null,
    description: null,
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    created_by: "alice",
    created_at: "2026-05-18T00:00:00Z",
    updated_at: "2026-05-18T00:00:00Z",
    canonical_prototype_id: null,
    ...overrides,
  } as DSComponent;
}

describe("<SlimInspectorSidebar>", () => {
  it("renders block name + slug + status + version", async () => {
    await mount(<SlimInspectorSidebar component={makeComponent()} slug="button" />);
    expect(
      container.querySelector('[data-testid="shotgun-stage-block-name"]')
        ?.textContent,
    ).toBe("Button");
    expect(
      container.querySelector('[data-testid="shotgun-stage-slug"]')?.textContent,
    ).toBe("button");
    expect(
      container.querySelector('[data-testid="shotgun-stage-status"]')
        ?.textContent,
    ).toBe("approved");
    expect(
      container.querySelector('[data-testid="shotgun-stage-version"]')
        ?.textContent,
    ).toBe("v7");
  });

  it("renders each prose field line-clamped", async () => {
    await mount(<SlimInspectorSidebar component={makeComponent()} slug="button" />);
    for (const key of ["when_used", "how_behaves", "interactions", "information"]) {
      const field = container.querySelector(
        `[data-testid="shotgun-stage-prose-${key}"]`,
      );
      expect(field).not.toBeNull();
      const para = field?.querySelector("p");
      expect(para?.className).toContain("line-clamp-4");
    }
  });

  it("Full Inspector disclosure starts closed and toggles on click", async () => {
    await mount(<SlimInspectorSidebar component={makeComponent()} slug="button" />);
    const wrapper = container.querySelector(
      '[data-testid="shotgun-stage-full-inspector"]',
    );
    expect(wrapper?.getAttribute("data-open")).toBe("false");
    expect(
      container.querySelector(
        '[data-testid="shotgun-stage-full-inspector-link-tokens"]',
      ),
    ).toBeNull();

    const toggle = container.querySelector(
      '[data-testid="shotgun-stage-full-inspector-toggle"]',
    ) as HTMLButtonElement;
    await act(async () => {
      toggle.click();
    });
    expect(
      container
        .querySelector('[data-testid="shotgun-stage-full-inspector"]')
        ?.getAttribute("data-open"),
    ).toBe("true");

    // Each tab gets its own link, deep-linked to ``?tab=<tab>``.
    const tokensLink = container.querySelector(
      '[data-testid="shotgun-stage-full-inspector-link-tokens"]',
    ) as HTMLAnchorElement;
    expect(tokensLink?.getAttribute("href")).toBe(
      "/design-system/inspector/button?tab=tokens",
    );
  });

  it("falls back to the slug when the component hasn't loaded", async () => {
    await mount(<SlimInspectorSidebar component={null} slug="button" />);
    expect(
      container.querySelector('[data-testid="shotgun-stage-block-name"]')
        ?.textContent,
    ).toBe("button");
  });
});
