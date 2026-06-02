/**
 * Component tests for <VariantCard> — focused on the NEURA-532 fix.
 *
 * Validates:
 *  - host-relative ``/static/prototypes/*`` is rewritten to
 *    ``/api/static/prototypes/*`` so it routes through the Next.js
 *    proxy instead of resolving against the frontend host,
 *  - a skeleton placeholder is rendered until the <img> reports load,
 *  - the "image unavailable" placeholder shows on a 404 / onError,
 *  - absolute URLs are left untouched (future R2/S3 backends),
 *  - alt text identifies the variant and the run for accessibility.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  Prototype,
  PrototypeFeedback,
} from "@/lib/design-system/types";

vi.mock("@/lib/design-system/shotgun", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/shotgun")
  >("@/lib/design-system/shotgun");
  return {
    ...actual,
    submitPrototypeFeedback: vi.fn(),
  };
});

vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

import { VariantCard } from "../shotgun/variant-card";

let container: HTMLDivElement;
let root: Root;

function makeVariant(overrides: Partial<Prototype> = {}): Prototype {
  return {
    id: "proto-abc-123",
    target_kind: "component",
    target_id: "tgt-1",
    source: "llm_generated",
    image_url: "/static/prototypes/run-xyz/v2.png",
    thumbnail_url: null,
    video_url: null,
    is_live_rendition: false,
    prompt: null,
    model: "claude_opus_4_7",
    parent_id: null,
    notes: null,
    created_by: "shotgun",
    created_at: "2026-05-18T00:00:00Z",
    run_id: "run-xyz-1234",
    variant_index: 2,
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

afterEach(() => {
  act(() => {
    root.unmount();
  });
  document.body.removeChild(container);
});

const emptyFeedback: PrototypeFeedback[] = [];

describe("<VariantCard> image rendering (NEURA-532)", () => {
  it("rewrites /static/prototypes/* to /api/static/prototypes/* (cross-origin fix)", async () => {
    const variant = makeVariant({ image_url: "/static/prototypes/run-x/v0.png" });
    await mount(
      <VariantCard variant={variant} runId="run-x" feedback={emptyFeedback} />,
    );
    const img = container.querySelector("img");
    expect(img).not.toBeNull();
    expect(new URL(img?.src ?? "").pathname).toBe(
      "/api/static/prototypes/run-x/v0.png",
    );
  });

  it("renders a skeleton while the image is still loading", async () => {
    const variant = makeVariant();
    await mount(
      <VariantCard variant={variant} runId="run-xyz" feedback={emptyFeedback} />,
    );
    const skeleton = container.querySelector(
      `[data-testid='shotgun-variant-skeleton-${variant.id}']`,
    );
    expect(skeleton).not.toBeNull();
  });

  it("hides the skeleton and shows the image once onLoad fires", async () => {
    const variant = makeVariant();
    await mount(
      <VariantCard variant={variant} runId="run-xyz" feedback={emptyFeedback} />,
    );
    const img = container.querySelector("img") as HTMLImageElement;
    expect(img).not.toBeNull();
    await act(async () => {
      img.dispatchEvent(new Event("load"));
    });
    const skeleton = container.querySelector(
      `[data-testid='shotgun-variant-skeleton-${variant.id}']`,
    );
    expect(skeleton).toBeNull();
    expect(img.className).toContain("opacity-100");
  });

  it("shows the 'image unavailable' placeholder on onError (ephemeral filesystem)", async () => {
    const variant = makeVariant();
    await mount(
      <VariantCard variant={variant} runId="run-xyz" feedback={emptyFeedback} />,
    );
    const img = container.querySelector("img") as HTMLImageElement;
    expect(img).not.toBeNull();
    await act(async () => {
      img.dispatchEvent(new Event("error"));
    });
    const missing = container.querySelector(
      `[data-testid='shotgun-variant-missing-${variant.id}']`,
    );
    expect(missing).not.toBeNull();
    // The <img> element is removed once we switch to the placeholder so
    // the browser stops retrying.
    expect(container.querySelector("img")).toBeNull();
  });

  it("leaves absolute URLs untouched (future R2/S3 backends)", async () => {
    const variant = makeVariant({
      image_url: "https://r2.example.com/proto/v0.png",
    });
    await mount(
      <VariantCard variant={variant} runId="run-x" feedback={emptyFeedback} />,
    );
    const img = container.querySelector("img");
    expect(img?.getAttribute("src")).toBe(
      "https://r2.example.com/proto/v0.png",
    );
  });

  it("uses an accessible alt that identifies the variant and the run", async () => {
    const variant = makeVariant({ variant_index: 3 });
    await mount(
      <VariantCard
        variant={variant}
        runId="run-xyz-1234"
        feedback={emptyFeedback}
      />,
    );
    const img = container.querySelector("img");
    expect(img?.getAttribute("alt")).toBe("Variant #3 (run run-xyz-)");
  });

  it(
    "lets the image drive the card height (NEURA-546: masonry-friendly, " +
      "no forced aspect ratio)",
    async () => {
      const variant = makeVariant();
      await mount(
        <VariantCard
          variant={variant}
          runId="run-xyz"
          feedback={emptyFeedback}
        />,
      );
      const wrapper = container.querySelector(
        `[data-testid='shotgun-variant-image-${variant.id}']`,
      );
      expect(wrapper).not.toBeNull();
      // No aspect-* lock — masonry packs natural heights via
      // ``break-inside-avoid``.
      expect(wrapper?.className).not.toContain("aspect-square");
      expect(wrapper?.className).not.toMatch(/aspect-\[/);
    },
  );
});
