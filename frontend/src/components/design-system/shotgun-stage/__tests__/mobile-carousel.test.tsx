/**
 * Mobile carousel tests — focus on:
 *  - one slide per variant (DOM count)
 *  - top pagination dots reflect the variant count + initial active=0
 *  - dot click scrolls to that slide (smoke — we mock scrollIntoView)
 *  - drawer handle exists and shows the active variant label
 */
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  Prototype,
  PrototypeFeedback,
} from "@/lib/design-system/types";

// vaul Drawer relies on global ResizeObserver / IntersectionObserver. The
// carousel itself uses IntersectionObserver too — stub minimal shims so
// happy-dom doesn't choke.
class _MockIO {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
(globalThis as unknown as { IntersectionObserver: typeof IntersectionObserver }).IntersectionObserver =
  _MockIO as unknown as typeof IntersectionObserver;

vi.mock("@/lib/design-system/shotgun", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/shotgun")
  >("@/lib/design-system/shotgun");
  return {
    ...actual,
    submitPrototypeFeedback: vi.fn().mockResolvedValue(undefined),
  };
});

import { MobileCarousel } from "../mobile-carousel";

let container: HTMLDivElement;
let root: Root;

function makeVariant(idx: number): Prototype {
  return {
    id: `proto-${idx}`,
    target_kind: "component",
    target_id: "tgt-1",
    source: "llm_generated",
    image_url: `/static/prototypes/run-x/v${idx}.png`,
    thumbnail_url: null,
    video_url: null,
    is_live_rendition: false,
    prompt: `Variant prompt ${idx}`,
    model: null,
    parent_id: null,
    notes: null,
    created_by: "shotgun",
    created_at: "2026-05-18T00:00:00Z",
    run_id: "run-xyz",
    variant_index: idx,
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
  // Stub scrollIntoView — happy-dom doesn't implement it.
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  act(() => {
    root.unmount();
  });
  document.body.removeChild(container);
});

describe("<MobileCarousel>", () => {
  it("renders one slide per variant", async () => {
    const variants = [makeVariant(1), makeVariant(2), makeVariant(3)];
    const feedback: Record<string, PrototypeFeedback[]> = {};
    await mount(
      <MobileCarousel
        variants={variants}
        feedbackByPrototype={feedback}
        canonicalId={null}
        onPromote={() => {}}
        promotingId={null}
      />,
    );
    expect(
      container.querySelectorAll("[data-testid^='shotgun-mobile-slide-']").length,
    ).toBe(3);
  });

  it("renders pagination dots + the first is active", async () => {
    const variants = [makeVariant(1), makeVariant(2)];
    await mount(
      <MobileCarousel
        variants={variants}
        feedbackByPrototype={{}}
        canonicalId={null}
        onPromote={() => {}}
        promotingId={null}
      />,
    );
    const dots = container.querySelectorAll(
      "[data-testid^='shotgun-mobile-dot-']",
    );
    expect(dots.length).toBe(2);
    expect(dots[0]?.getAttribute("data-active")).toBe("true");
    expect(dots[1]?.getAttribute("data-active")).toBe("false");
  });

  it("invokes scrollIntoView when a non-active dot is clicked", async () => {
    const variants = [makeVariant(1), makeVariant(2)];
    await mount(
      <MobileCarousel
        variants={variants}
        feedbackByPrototype={{}}
        canonicalId={null}
        onPromote={() => {}}
        promotingId={null}
      />,
    );
    const dot1 = container.querySelector(
      "[data-testid='shotgun-mobile-dot-1']",
    ) as HTMLButtonElement;
    await act(async () => {
      dot1.click();
    });
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it("shows the drawer handle with the active variant label", async () => {
    const variants = [makeVariant(1)];
    await mount(
      <MobileCarousel
        variants={variants}
        feedbackByPrototype={{}}
        canonicalId={null}
        onPromote={() => {}}
        promotingId={null}
      />,
    );
    const label = container.querySelector(
      '[data-testid="shotgun-mobile-drawer-variant-label"]',
    );
    expect(label?.textContent).toBe("Variant 1");
  });

  it("renders an empty state when given no variants", async () => {
    await mount(
      <MobileCarousel
        variants={[]}
        feedbackByPrototype={{}}
        canonicalId={null}
        onPromote={() => {}}
        promotingId={null}
      />,
    );
    expect(
      container.querySelector('[data-testid="shotgun-mobile-empty"]'),
    ).not.toBeNull();
  });
});
