/**
 * Component test for <StepReview>.
 *
 * Verifies the summary card renders every field, "Create draft"
 * submits the right payload, and a successful response fires
 * onCreated with the backend's component shape.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ComponentCreateInput } from "@/lib/design-system/create-component";
import type { DSComponent, BlockCode } from "@/lib/design-system/types";

interface CreateCall {
  body: ComponentCreateInput;
}
interface BlockCodeCall {
  kind: string;
  slug: string;
  language: string;
  source: string;
}

const createCalls: CreateCall[] = [];
const blockCodeCalls: BlockCodeCall[] = [];
let createImpl: (input: ComponentCreateInput) => Promise<DSComponent> = async (
  input,
) => ({
  id: "new-id",
  slug: input.slug,
  name: input.name,
  when_used: input.when_used,
  how_behaves: input.how_behaves,
  interactions: input.interactions,
  information: input.information,
  status: "draft",
  version: 1,
  created_by: "test@abhirupghosh.com",
  created_at: new Date().toISOString(),
  updated_at: null,
  canonical_prototype_id: null,
  category: input.category ?? null,
  tags: [],
  component_path: null,
  props_schema: input.props_schema ?? null,
  default_props: input.default_props ?? null,
  storybook_ref: null,
  description: null,
});

vi.mock("@/lib/design-system/create-component", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/create-component")
  >("@/lib/design-system/create-component");
  return {
    ...actual,
    createComponent: (input: ComponentCreateInput) => {
      createCalls.push({ body: input });
      return createImpl(input);
    },
  };
});

vi.mock("@/lib/design-system/block-code", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/block-code")
  >("@/lib/design-system/block-code");
  return {
    ...actual,
    saveBlockCode: async (
      kind: string,
      slug: string,
      language: string,
      body: { source: string },
    ): Promise<BlockCode> => {
      blockCodeCalls.push({ kind, slug, language, source: body.source });
      return {
        id: "code-id",
        target_kind: kind as BlockCode["target_kind"],
        target_id: "tgt",
        language: language as BlockCode["language"],
        source: body.source,
        version: 1,
        is_current: true,
        status: "draft",
        parent_id: null,
        created_by: "test@abhirupghosh.com",
        created_at: new Date().toISOString(),
      };
    },
  };
});

import { StepReview } from "../step-review";
import { makeInitialState, type WizardState } from "../wizard-state";

let container: HTMLDivElement;
let root: Root;

async function mount(state: WizardState, onCreated: (c: DSComponent) => void): Promise<void> {
  await act(async () => {
    root.render(<StepReview state={state} onCreated={onCreated} />);
  });
}

function makeFilledState(overrides: Partial<WizardState> = {}): WizardState {
  return {
    ...makeInitialState(),
    name: "Action Button",
    slug: "action-button",
    category: "action",
    when_used: "When you need a clear primary action.",
    how_behaves: "Default → hover → pressed → loading.",
    interactions: "Enter / space activate; aria-pressed when toggled.",
    information: "Accepts label, variant, onClick.",
    code: "",
    codeSkipped: true,
    ...overrides,
  };
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  createCalls.length = 0;
  blockCodeCalls.length = 0;
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

describe("<StepReview>", () => {
  it("renders every entered field in the summary", async () => {
    await mount(makeFilledState(), () => {});
    const summary = container.querySelector(
      "[data-testid='step-review-summary']",
    ) as HTMLElement;
    expect(summary.textContent).toContain("Action Button");
    expect(summary.textContent).toContain("action-button");
    expect(summary.textContent).toContain("When you need a clear primary action.");
    expect(summary.textContent).toContain("action");
  });

  it("Create draft POSTs the expected body and calls onCreated", async () => {
    const onCreated = vi.fn();
    await mount(makeFilledState(), onCreated);

    const submit = container.querySelector(
      "[data-testid='step-review-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(createCalls).toHaveLength(1);
    expect(createCalls[0].body).toMatchObject({
      slug: "action-button",
      name: "Action Button",
      category: "action",
      when_used: "When you need a clear primary action.",
      how_behaves: "Default → hover → pressed → loading.",
      interactions: "Enter / space activate; aria-pressed when toggled.",
      information: "Accepts label, variant, onClick.",
    });
    // Code was skipped — no block-code PUT.
    expect(blockCodeCalls).toHaveLength(0);
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it("also PUTs the initial code when the user did not skip step 4", async () => {
    const onCreated = vi.fn();
    await mount(
      makeFilledState({
        codeSkipped: false,
        code: "export default function App(){return null;}\n",
      }),
      onCreated,
    );

    const submit = container.querySelector(
      "[data-testid='step-review-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(blockCodeCalls).toHaveLength(1);
    expect(blockCodeCalls[0]).toMatchObject({
      kind: "component",
      slug: "action-button",
      language: "react_tsx",
    });
  });

  it("surfaces a friendly error message on a 409 conflict", async () => {
    createImpl = async () => {
      // Lazy-import to avoid pulling the real fetcher class at top.
      const mod = await import("@/lib/design-system/fetcher");
      throw new mod.DesignSystemFetchError(
        "Design-system POST failed: 409 Conflict",
        409,
        "/api/proxy/design-system/components",
        { error: "slug_exists" },
      );
    };
    const onCreated = vi.fn();
    await mount(makeFilledState(), onCreated);

    const submit = container.querySelector(
      "[data-testid='step-review-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });
    await act(async () => {
      await Promise.resolve();
    });

    const err = container.querySelector(
      "[data-testid='step-review-error']",
    ) as HTMLElement | null;
    expect(err).not.toBeNull();
    expect(err!.textContent).toMatch(/already exists/i);
    expect(onCreated).not.toHaveBeenCalled();
  });
});
