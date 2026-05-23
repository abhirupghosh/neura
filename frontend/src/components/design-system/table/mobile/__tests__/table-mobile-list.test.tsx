/**
 * Component test for <TableMobileList>.
 *
 * Locks in the Phase 16 spec:
 *   - Renders one section per entity kind that has rows, sorted by name.
 *   - Search input filters cards by slug / name / summary across all
 *     entity kinds at once.
 *   - Tapping a card invokes `onNavigate` with the row's slug.
 *
 * The foundation SWR hooks are mocked at the module boundary so the
 * test runs in happy-dom without a backend.
 *
 * Phase 16, NEURA-529.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  ActionSequence,
  DSComponent,
  Flow,
  Page,
  Screen,
  Section,
} from "@/lib/design-system/types";

// ---------- Module-level mocks ----------

function buildBase<T extends { id: string; slug: string; name: string }>(
  base: T,
  overrides: Partial<{
    when_used: string;
    how_behaves: string;
    interactions: string;
    information: string;
    status: string;
    version: number;
    created_by: string | null;
    created_at: string | null;
    updated_at: string | null;
    canonical_prototype_id: string | null;
  }> = {},
) {
  return {
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "approved" as const,
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    ...overrides,
    ...base,
  };
}

const componentsData: DSComponent[] = [
  {
    ...buildBase({ id: "c1", slug: "button", name: "Button" }),
    category: "action",
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: "Primary CTA",
  } as DSComponent,
  {
    ...buildBase({ id: "c2", slug: "alert", name: "Alert" }),
    category: "feedback",
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: "Inline notification",
  } as DSComponent,
];

const sectionsData: Section[] = [
  {
    ...buildBase({ id: "s1", slug: "hero-section", name: "Hero" }),
    shell_area: null,
    layout_config: null,
    parent_section_id: null,
    storybook_ref: null,
    description: "Top of page",
  } as Section,
];

const flowsData: Flow[] = [
  {
    ...buildBase({ id: "f1", slug: "onboarding", name: "Onboarding" }),
    user_persona: null,
    surface: null,
    success_criteria: null,
    design_principles: null,
    anti_patterns: null,
    feature_area: null,
    actions_summary: null,
    use_cases: [],
    description: "First-run UX",
  } as Flow,
];

const screensData: Screen[] = [];
const pagesData: Page[] = [];
const sequencesData: ActionSequence[] = [];

vi.mock("@/lib/design-system/hooks", () => ({
  useComponents: () => ({
    data: componentsData,
    isLoading: false,
    error: null,
  }),
  useSections: () => ({ data: sectionsData, isLoading: false, error: null }),
  useScreens: () => ({ data: screensData, isLoading: false, error: null }),
  usePages: () => ({ data: pagesData, isLoading: false, error: null }),
  useFlows: () => ({ data: flowsData, isLoading: false, error: null }),
  useSequences: () => ({
    data: sequencesData,
    isLoading: false,
    error: null,
  }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

import { TableMobileList } from "../table-mobile-list";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function fireInput(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

describe("<TableMobileList>", () => {
  it("renders sections grouped by kind, sorted by name", async () => {
    await mount(<TableMobileList />);
    expect(
      container.querySelector("[data-testid='table-mobile-list']"),
    ).not.toBeNull();

    expect(
      container.querySelector(
        "[data-testid='table-mobile-section-components']",
      ),
    ).not.toBeNull();
    expect(
      container.querySelector(
        "[data-testid='table-mobile-section-sections']",
      ),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='table-mobile-section-flows']"),
    ).not.toBeNull();
    // No screens / pages / sequences data → no section.
    expect(
      container.querySelector("[data-testid='table-mobile-section-screens']"),
    ).toBeNull();

    // Components sorted: Alert before Button.
    const componentCards = Array.from(
      container.querySelectorAll(
        "[data-testid='table-mobile-section-components'] button[data-testid^='table-mobile-card-']",
      ),
    );
    expect(componentCards.map((c) => c.getAttribute("data-testid"))).toEqual([
      "table-mobile-card-alert",
      "table-mobile-card-button",
    ]);
  });

  it("renders the column-equivalent label/value fields on the component card", async () => {
    await mount(<TableMobileList />);
    const status = container.querySelector(
      "[data-testid='table-mobile-card-button-field-status']",
    );
    expect(status?.textContent).toBe("approved");

    const category = container.querySelector(
      "[data-testid='table-mobile-card-button-field-category']",
    );
    expect(category?.textContent).toContain("action");

    const version = container.querySelector(
      "[data-testid='table-mobile-card-button-field-version']",
    );
    expect(version?.textContent).toBe("v1");
  });

  it("filters cards across all kinds via the search input", async () => {
    await mount(<TableMobileList />);
    const input = container.querySelector(
      "[data-testid='table-mobile-search']",
    ) as HTMLInputElement;
    expect(input).not.toBeNull();

    await act(async () => {
      fireInput(input, "onboarding");
    });

    expect(
      container.querySelector("[data-testid='table-mobile-card-onboarding']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='table-mobile-card-button']"),
    ).toBeNull();
    expect(
      container.querySelector("[data-testid='table-mobile-card-alert']"),
    ).toBeNull();
  });

  it("invokes onNavigate with the row slug on card tap", async () => {
    const onNavigate = vi.fn();
    await mount(<TableMobileList onNavigate={onNavigate} />);
    const card = container.querySelector(
      "[data-testid='table-mobile-card-onboarding']",
    ) as HTMLButtonElement;
    expect(card).not.toBeNull();
    await act(async () => {
      card.click();
    });
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate).toHaveBeenCalledWith("onboarding");
  });
});
