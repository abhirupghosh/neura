/**
 * Component tests for <ShotgunLightbox> — NEURA-549 layout follow-up.
 *
 * Locks in:
 *   - Image pane dominates the viewport (grid template is the
 *     ``minmax(0,3fr)_minmax(280px,320px)`` flavour, not the old
 *     ``1fr_360px`` 60/40 split).
 *   - A "Hide details" / "Show details" toggle is rendered on the
 *     image pane and flips both the aria-pressed state and the
 *     grid template on the DialogContent.
 *   - The ``i`` keyboard shortcut toggles the side rail.
 *   - Left / Right arrow nav still works (regression guard for the
 *     keyboard-handler refactor that added the ``i`` branch).
 *
 * Radix Dialog portals out of the React tree, so all DOM queries use
 * ``document.querySelector`` rather than the local container.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  Prototype,
  PrototypeFeedback,
} from "@/lib/design-system/types";

vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

vi.mock("@/lib/design-system/shotgun", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/shotgun")
  >("@/lib/design-system/shotgun");
  return {
    ...actual,
    promotePrototypeToCanonical: vi.fn().mockResolvedValue(undefined),
  };
});

import { ShotgunLightbox } from "../shotgun-lightbox";

let container: HTMLDivElement;
let root: Root;

function makeVariant(overrides: Partial<Prototype> = {}): Prototype {
  return {
    id: "proto-abc-123",
    target_kind: "component",
    target_id: "tgt-1",
    source: "llm_generated",
    image_url: "/static/prototypes/run-xyz/v0.png",
    thumbnail_url: null,
    video_url: null,
    is_live_rendition: false,
    prompt: null,
    model: "claude_opus_4_7",
    parent_id: null,
    notes: null,
    created_by: "shotgun",
    created_at: "2026-05-19T00:00:00Z",
    run_id: "run-xyz-1234",
    variant_index: 0,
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
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

const emptyFeedbackByPrototype: Record<string, PrototypeFeedback[]> = {};

describe("<ShotgunLightbox> NEURA-549 layout", () => {
  it("renders the dialog with image-dominant grid weights when details are open", async () => {
    const variant = makeVariant({ id: "proto-1", variant_index: 1 });
    await mount(
      <ShotgunLightbox
        variants={[variant]}
        activeId={variant.id}
        onActiveIdChange={vi.fn()}
        runId="run-xyz"
        feedbackByPrototype={emptyFeedbackByPrototype}
      />,
    );

    const dialog = document.querySelector(
      `[data-testid='shotgun-lightbox-${variant.id}']`,
    ) as HTMLElement | null;
    expect(dialog).not.toBeNull();

    // Image-dominant flag is a stable hook for downstream e2e too.
    expect(dialog?.getAttribute("data-image-dominant")).toBe("true");
    expect(dialog?.getAttribute("data-details-open")).toBe("true");

    // Image gets ~3fr, metadata clamped to a narrow rail. The old
    // ``1fr_360px`` split must not regress.
    expect(dialog?.className).toContain(
      "lg:grid-cols-[minmax(0,3fr)_minmax(280px,320px)]",
    );
    expect(dialog?.className).not.toContain("lg:grid-cols-[1fr_360px]");
  });

  it("collapses the metadata side panel when the user clicks the toggle", async () => {
    const variant = makeVariant({ id: "proto-2" });
    await mount(
      <ShotgunLightbox
        variants={[variant]}
        activeId={variant.id}
        onActiveIdChange={vi.fn()}
        runId="run-xyz"
        feedbackByPrototype={emptyFeedbackByPrototype}
      />,
    );

    const dialog = () =>
      document.querySelector(
        `[data-testid='shotgun-lightbox-${variant.id}']`,
      ) as HTMLElement | null;
    const aside = () =>
      document.querySelector(
        `[data-testid='shotgun-lightbox-meta-${variant.id}']`,
      ) as HTMLElement | null;
    const toggle = () =>
      document.querySelector(
        "[data-testid='shotgun-lightbox-toggle-details']",
      ) as HTMLButtonElement | null;

    // Open by default.
    expect(dialog()?.getAttribute("data-details-open")).toBe("true");
    expect(toggle()?.getAttribute("aria-pressed")).toBe("true");
    expect(toggle()?.getAttribute("aria-label")).toBe("Hide details");
    expect(aside()).not.toBeNull();
    expect(aside()?.hidden).toBe(false);

    // Click to hide.
    await act(async () => {
      toggle()?.click();
    });

    expect(dialog()?.getAttribute("data-details-open")).toBe("false");
    expect(toggle()?.getAttribute("aria-pressed")).toBe("false");
    expect(toggle()?.getAttribute("aria-label")).toBe("Show details");
    // Grid collapses to single-column so the image takes the full width.
    expect(dialog()?.className).toContain("lg:grid-cols-1");
    // ``hidden`` attribute removes the aside from the a11y tree.
    expect(aside()?.hidden).toBe(true);

    // Click again to reopen.
    await act(async () => {
      toggle()?.click();
    });
    expect(dialog()?.getAttribute("data-details-open")).toBe("true");
    expect(aside()?.hidden).toBe(false);
  });

  it("toggles the details panel on the 'i' key", async () => {
    const variant = makeVariant({ id: "proto-3" });
    await mount(
      <ShotgunLightbox
        variants={[variant]}
        activeId={variant.id}
        onActiveIdChange={vi.fn()}
        runId="run-xyz"
        feedbackByPrototype={emptyFeedbackByPrototype}
      />,
    );

    const dialog = () =>
      document.querySelector(
        `[data-testid='shotgun-lightbox-${variant.id}']`,
      ) as HTMLElement | null;

    expect(dialog()?.getAttribute("data-details-open")).toBe("true");

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "i" }));
    });
    expect(dialog()?.getAttribute("data-details-open")).toBe("false");

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "I" }));
    });
    expect(dialog()?.getAttribute("data-details-open")).toBe("true");

    // Modifier-held 'i' must NOT toggle (Cmd+I / Ctrl+I belongs to the
    // browser / future inline editor).
    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "i", metaKey: true }),
      );
    });
    expect(dialog()?.getAttribute("data-details-open")).toBe("true");
  });

  it("keeps arrow-key navigation working after the 'i' branch was added", async () => {
    const a = makeVariant({ id: "proto-a", variant_index: 0 });
    const b = makeVariant({ id: "proto-b", variant_index: 1 });
    const c = makeVariant({ id: "proto-c", variant_index: 2 });
    const onChange = vi.fn();

    await mount(
      <ShotgunLightbox
        variants={[a, b, c]}
        activeId={b.id}
        onActiveIdChange={onChange}
        runId="run-xyz"
        feedbackByPrototype={emptyFeedbackByPrototype}
      />,
    );

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight" }));
    });
    expect(onChange).toHaveBeenLastCalledWith(c.id);

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft" }));
    });
    // Started at b, so ArrowLeft pops to a (handler reads activeIndex
    // from the prop, which hasn't moved in this test harness).
    expect(onChange).toHaveBeenLastCalledWith(a.id);
  });
});
