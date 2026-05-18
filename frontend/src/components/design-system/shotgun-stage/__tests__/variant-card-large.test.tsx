/**
 * <VariantCardLarge> component tests — focus on the differentiators
 * from the smaller right-rail card:
 *
 *  - prompt is rendered (line-clamp-2)
 *  - "Use as base" checkbox toggles via the parent's handler
 *  - "Promote" button is shown when not canonical, hidden when canonical
 *  - Canonical state renders the ring + the "Canonical" badge
 *  - Feedback button passes vote payload through (immediate flush)
 */
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  Prototype,
  PrototypeFeedback,
} from "@/lib/design-system/types";

const submitFeedback = vi.fn();

vi.mock("@/lib/design-system/shotgun", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/shotgun")
  >("@/lib/design-system/shotgun");
  return {
    ...actual,
    submitPrototypeFeedback: (...args: unknown[]) =>
      submitFeedback(...args) ?? Promise.resolve(),
  };
});

vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

import { VariantCardLarge } from "../variant-card-large";

let container: HTMLDivElement;
let root: Root;

function makeVariant(overrides: Partial<Prototype> = {}): Prototype {
  return {
    id: "proto-1",
    target_kind: "component",
    target_id: "tgt-1",
    source: "llm_generated",
    image_url: "/static/prototypes/run-xyz/v1.png",
    thumbnail_url: null,
    video_url: null,
    is_live_rendition: false,
    prompt: "A minimal button with a teal background and white label.",
    model: null,
    parent_id: null,
    notes: null,
    created_by: "shotgun",
    created_at: "2026-05-18T00:00:00Z",
    run_id: "run-xyz-1234",
    variant_index: 1,
    ...overrides,
  };
}

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  submitFeedback.mockReset();
  submitFeedback.mockReturnValue(Promise.resolve());
});

afterEach(() => {
  act(() => {
    root.unmount();
  });
  document.body.removeChild(container);
});

const noFeedback: PrototypeFeedback[] = [];

describe("<VariantCardLarge>", () => {
  it("renders the prompt with line-clamp-2", async () => {
    const variant = makeVariant({
      prompt: "Some long prompt text that should be line-clamped to two lines.",
    });
    await mount(
      <VariantCardLarge
        variant={variant}
        runId="run-xyz"
        feedback={noFeedback}
        useAsBase={false}
        onToggleUseAsBase={() => {}}
        isCanonical={false}
        onPromote={() => {}}
        promoting={false}
      />,
    );
    const article = container.querySelector(
      '[data-testid="shotgun-stage-variant-proto-1"]',
    );
    const promptEl = article?.querySelector("p.line-clamp-2");
    expect(promptEl).not.toBeNull();
    expect(promptEl?.textContent).toContain("Some long prompt text");
  });

  it("calls onToggleUseAsBase when the checkbox is toggled", async () => {
    const toggle = vi.fn();
    await mount(
      <VariantCardLarge
        variant={makeVariant()}
        runId="run-x"
        feedback={noFeedback}
        useAsBase={false}
        onToggleUseAsBase={toggle}
        isCanonical={false}
        onPromote={() => {}}
        promoting={false}
      />,
    );
    const checkbox = container.querySelector(
      '[data-testid="shotgun-stage-use-as-base-proto-1"]',
    ) as HTMLInputElement;
    await act(async () => {
      checkbox.click();
    });
    expect(toggle).toHaveBeenCalledWith(true);
  });

  it("hides Promote and shows the Canonical badge when isCanonical=true", async () => {
    await mount(
      <VariantCardLarge
        variant={makeVariant()}
        runId="run-x"
        feedback={noFeedback}
        useAsBase={false}
        onToggleUseAsBase={() => {}}
        isCanonical={true}
        onPromote={() => {}}
        promoting={false}
      />,
    );
    expect(
      container.querySelector('[data-testid="shotgun-stage-promote-proto-1"]'),
    ).toBeNull();
    expect(
      container.querySelector(
        '[data-testid="shotgun-stage-canonical-badge-proto-1"]',
      ),
    ).not.toBeNull();
    const article = container.querySelector(
      '[data-testid="shotgun-stage-variant-proto-1"]',
    );
    expect(article?.getAttribute("data-canonical")).toBe("true");
  });

  it("invokes onPromote when the Promote button is clicked", async () => {
    const promote = vi.fn();
    await mount(
      <VariantCardLarge
        variant={makeVariant()}
        runId="run-x"
        feedback={noFeedback}
        useAsBase={false}
        onToggleUseAsBase={() => {}}
        isCanonical={false}
        onPromote={promote}
        promoting={false}
      />,
    );
    const btn = container.querySelector(
      '[data-testid="shotgun-stage-promote-proto-1"]',
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    expect(promote).toHaveBeenCalledTimes(1);
  });

  it("submits feedback on vote click", async () => {
    await mount(
      <VariantCardLarge
        variant={makeVariant()}
        runId="run-x"
        feedback={noFeedback}
        useAsBase={false}
        onToggleUseAsBase={() => {}}
        isCanonical={false}
        onPromote={() => {}}
        promoting={false}
      />,
    );
    const btn = container.querySelector(
      '[data-testid="shotgun-stage-vote-up-proto-1"]',
    ) as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    expect(submitFeedback).toHaveBeenCalledTimes(1);
    expect(submitFeedback.mock.calls[0]?.[0]).toBe("proto-1");
    expect(submitFeedback.mock.calls[0]?.[1]?.vote).toBe("thumbs_up");
  });
});
