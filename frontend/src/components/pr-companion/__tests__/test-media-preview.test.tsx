/**
 * Render tests for companion test-media cards and #evidence-{uuid} deep links.
 *
 * The frontend does not ship @testing-library/react; render via react-dom
 * into happy-dom, matching pr-comment-composer / evidence page tests.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { PrCompanion, PrCompanionTestMedia } from "@/lib/types";

vi.mock("next/dynamic", () => ({
  default: () => () => null,
}));

vi.mock("next/image", () => ({
  default: function MockImage({
    src,
    alt,
  }: {
    src: string;
    alt: string;
  }) {
    return <img src={src} alt={alt} />;
  },
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ prNumber: "42", owner: "acme", repo: "widgets" }),
}));

const swrState: {
  current: {
    data: PrCompanion | undefined;
    error: Error | undefined;
    isLoading: boolean;
  };
} = {
  current: { data: undefined, error: undefined, isLoading: true },
};

vi.mock("swr", () => ({
  default: () => swrState.current,
}));

import {
  PrCompanionPage,
  PrCompanionSurface,
} from "../pr-companion-page";

const EVIDENCE_ID = "11111111-1111-1111-1111-111111111111";
const PROXY_VIDEO = `/api/proxy/evidence/${EVIDENCE_ID}/media?v=ready`;
const PROXY_IMAGE = `/api/proxy/evidence/${EVIDENCE_ID}/media?v=pending`;

function mediaItem(overrides: Partial<PrCompanionTestMedia> = {}): PrCompanionTestMedia {
  return {
    id: `pr-evidence-${EVIDENCE_ID}`,
    title: "Browser clip",
    status: "failed",
    caption: "step 4",
    media_url: PROXY_VIDEO,
    content_type: "video/mp4",
    media_kind: "video",
    greptile_score: 3.2,
    sources: [],
    ...overrides,
  };
}

function companion(testMedia: PrCompanionTestMedia[]): PrCompanion {
  return {
    number: 42,
    title: "Enable video",
    repository: null,
    author: "ada",
    state: "open",
    base_branch: "main",
    head_branch: "feat/video",
    opened_at: "2026-08-13T00:00:00Z",
    updated_at: "2026-08-13T00:00:00Z",
    commit_count: 1,
    github_url: null,
    readiness: {
      status: "awaiting_approval",
      title: "Awaiting",
      blockers: [],
      approvals: 0,
      changes_requested: 0,
      merge_conflicts: false,
      greptile_score: null,
      browser_test_status: null,
    },
    evidence_timeline: [],
    linked_work: [],
    artifacts: [],
    test_media: testMedia,
    discussed_in: [],
    compiled_summary: [],
    per_asker_addenda: [],
  };
}

describe("TestMediaPreview", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    swrState.current = { data: undefined, error: undefined, isLoading: true };
    window.location.hash = "";
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("uses the pull request title as the heading and keeps Open out of the button row", async () => {
    await act(async () => {
      root.render(<PrCompanionSurface companion={companion([])} />);
    });
    expect(container.querySelector("h1")?.textContent).toBe("Enable video");
    const actionText = [...container.querySelectorAll("a, button")].map((node) => node.textContent ?? "");
    expect(actionText.some((text) => text.trim() === "Open")).toBe(false);
    expect(container.textContent).toContain("Open");
    expect(container.textContent).toContain("Open in GitHub");
  });

  it("keeps readiness metrics in a two-by-two, and one row on a wide screen", async () => {
    await act(async () => {
      root.render(<PrCompanionSurface companion={companion([mediaItem()])} />);
    });
    const metrics = container.querySelector("[data-testid=readiness-metrics]");
    expect(metrics?.className).toContain("grid");
    expect(metrics?.className).toContain("grid-cols-2");
    expect(metrics?.className).toContain("xl:grid-cols-4");
    expect(metrics?.className).not.toMatch(/(?:^|\s)grid-cols-4(?:\s|$)/);
    expect(metrics?.textContent).toContain("Approvals");
    expect(metrics?.textContent).toContain("Browser test");
    expect(metrics?.textContent).toContain("Changes requested");
  });

  it("sets id=evidence-{uuid} on the media card", async () => {
    await act(async () => {
      root.render(<PrCompanionSurface companion={companion([mediaItem()])} />);
    });
    const card = container.querySelector(`#evidence-${EVIDENCE_ID}`);
    expect(card).not.toBeNull();
  });

  it("uses the proxy media_url as the video source, never an R2 URL", async () => {
    await act(async () => {
      root.render(<PrCompanionSurface companion={companion([mediaItem()])} />);
    });
    const source = container.querySelector("video source");
    expect(source?.getAttribute("src")).toBe(PROXY_VIDEO);
    expect(source?.getAttribute("src") ?? "").not.toMatch(/r2|cloudflare|amazonaws/i);
  });

  it("uses the proxy media_url as the image src", async () => {
    await act(async () => {
      root.render(
        <PrCompanionSurface
          companion={companion([
            mediaItem({
              media_url: PROXY_IMAGE,
              content_type: "image/png",
              media_kind: "image",
            }),
          ])}
        />,
      );
    });
    const img = container.querySelector("img");
    expect(img?.getAttribute("src")).toBe(PROXY_IMAGE);
    expect(img?.getAttribute("src") ?? "").not.toMatch(/r2|cloudflare|amazonaws/i);
  });

  it("scrolls to #evidence-{uuid} after SWR hydrates the card", async () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    window.location.hash = `#evidence-${EVIDENCE_ID}`;

    await act(async () => {
      root.render(<PrCompanionPage />);
    });
    expect(container.querySelector(`#evidence-${EVIDENCE_ID}`)).toBeNull();
    expect(scrollIntoView).not.toHaveBeenCalled();

    swrState.current = {
      data: companion([mediaItem()]),
      error: undefined,
      isLoading: false,
    };
    await act(async () => {
      root.render(<PrCompanionPage />);
    });
    expect(container.querySelector(`#evidence-${EVIDENCE_ID}`)).not.toBeNull();
    expect(scrollIntoView).toHaveBeenCalled();
  });

  it("re-scrolls after late-inserted content above the hash target", async () => {
    vi.useFakeTimers();
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    window.location.hash = `#evidence-${EVIDENCE_ID}`;

    await act(async () => {
      root.render(<PrCompanionSurface companion={companion([mediaItem()])} />);
    });
    const callsAfterMount = scrollIntoView.mock.calls.length;
    expect(callsAfterMount).toBeGreaterThan(0);

    const spacer = document.createElement("div");
    spacer.setAttribute("data-testid", "late-panel");
    spacer.style.height = "2400px";
    container.insertBefore(spacer, container.firstChild);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(scrollIntoView.mock.calls.length).toBeGreaterThan(callsAfterMount);
    vi.useRealTimers();
  });

  it("remounts the video when media_url flips from pending WebM to ready MP4", async () => {
    await act(async () => {
      root.render(
        <PrCompanionSurface
          companion={companion([
            mediaItem({
              media_url: `/api/proxy/evidence/${EVIDENCE_ID}/media?v=pending`,
              content_type: "video/webm",
            }),
          ])}
        />,
      );
    });
    expect(container.querySelector("video source")?.getAttribute("src")).toContain(
      "v=pending",
    );

    await act(async () => {
      root.render(
        <PrCompanionSurface
          companion={companion([
            mediaItem({
              media_url: `/api/proxy/evidence/${EVIDENCE_ID}/media?v=ready`,
              content_type: "video/mp4",
            }),
          ])}
        />,
      );
    });
    const source = container.querySelector("video source");
    expect(source?.getAttribute("src")).toContain("v=ready");
    expect(source?.hasAttribute("type")).toBe(false);
  });

  it("does not pin video/mp4 when GET /media may fall back to WebM", async () => {
    await act(async () => {
      root.render(
        <PrCompanionSurface
          companion={companion([
            mediaItem({
              media_url: PROXY_VIDEO,
              content_type: "video/mp4",
            }),
          ])}
        />,
      );
    });
    const source = container.querySelector("video source");
    expect(source?.getAttribute("src")).toBe(PROXY_VIDEO);
    expect(source?.hasAttribute("type")).toBe(false);
  });
});
