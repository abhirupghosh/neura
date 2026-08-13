import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import EvidencePlayerPage from "./page";
import {
  EvidenceApiError,
  useEvidence,
  type EvidenceDetail,
} from "@/lib/api/evidence";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "11111111-1111-1111-1111-111111111111" }),
}));

vi.mock("@/lib/api/evidence", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/evidence")>(
    "@/lib/api/evidence",
  );
  return {
    ...actual,
    useEvidence: vi.fn(),
  };
});

const useEvidenceMock = vi.mocked(useEvidence);

const EVIDENCE_ID = "11111111-1111-1111-1111-111111111111";
const R2_URL = "https://pub-abc.r2.dev/evidence/clip.webm";

function detail(overrides: Partial<EvidenceDetail> = {}): EvidenceDetail {
  return {
    id: EVIDENCE_ID,
    kind: "video",
    status: "ready",
    title: "Checkout flow",
    filename: "clip.webm",
    content_type: "video/webm",
    size_bytes: 2048,
    metadata: { media_kind: "video", public_url: R2_URL },
    player_url: `https://neura.abhirupghosh.com/evidence/${EVIDENCE_ID}`,
    attachments: [
      {
        id: "22222222-2222-2222-2222-222222222222",
        evidence_id: EVIDENCE_ID,
        kind: "github_pr",
        repo: "abhirupghosh/neura",
        pr_number: 42,
        issue_number: null,
        branch: null,
        created_at: "2026-08-13T00:00:00Z",
      },
    ],
    transcode: { status: "pending" },
    created_at: "2026-08-13T00:00:00Z",
    ...overrides,
  };
}

function hookValue(
  overrides: Partial<ReturnType<typeof useEvidence>> = {},
): ReturnType<typeof useEvidence> {
  return {
    data: undefined,
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
    ...overrides,
  } as ReturnType<typeof useEvidence>;
}

describe("EvidencePlayerPage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    useEvidenceMock.mockReturnValue(hookValue({ data: detail() }));
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    vi.clearAllMocks();
  });

  it("renders a video whose src is the proxy media path, never an R2 URL", async () => {
    await act(async () => {
      root.render(<EvidencePlayerPage />);
    });

    const video = container.querySelector("video");
    expect(video).toBeTruthy();
    expect(video?.getAttribute("controls")).not.toBeNull();
    expect(video?.getAttribute("src")).toBe(
      `/api/proxy/evidence/${EVIDENCE_ID}/media?v=pending`,
    );
    expect(container.innerHTML).not.toContain(R2_URL);
    expect(container.textContent).toContain("Checkout flow");
    expect(container.textContent).toContain("clip.webm");
    expect(container.textContent).toContain("video");
    expect(container.textContent).toContain("Transcode pending");
    expect(container.textContent).toContain("abhirupghosh/neura#42");
  });

  it("switches the video src to v=ready after transcode completes", async () => {
    useEvidenceMock.mockReturnValue(
      hookValue({
        data: detail({ transcode: { status: "ready", mp4_r2_key: "derived.mp4" } }),
      }),
    );

    await act(async () => {
      root.render(<EvidencePlayerPage />);
    });

    const video = container.querySelector("video");
    expect(video?.getAttribute("src")).toBe(
      `/api/proxy/evidence/${EVIDENCE_ID}/media?v=ready`,
    );
    expect(container.textContent).toContain("Transcode ready");
  });

  it("renders an image for jpeg/webp evidence through the same proxy path", async () => {
    useEvidenceMock.mockReturnValue(
      hookValue({
        data: detail({
          kind: "screenshot",
          title: "Failure shot",
          filename: "fail.jpg",
          content_type: "image/jpeg",
          metadata: { media_kind: "image" },
          transcode: null,
        }),
      }),
    );

    await act(async () => {
      root.render(<EvidencePlayerPage />);
    });

    const img = container.querySelector("img");
    expect(img).toBeTruthy();
    expect(img?.getAttribute("src")).toBe(`/api/proxy/evidence/${EVIDENCE_ID}/media`);
    expect(container.querySelector("video")).toBeNull();
    expect(container.textContent).toContain("Failure shot");
    expect(container.textContent).toContain("fail.jpg");
  });

  it("shows an empty not-found state on 404", async () => {
    useEvidenceMock.mockReturnValue(
      hookValue({
        error: new EvidenceApiError(404, "Evidence not found"),
      }),
    );

    await act(async () => {
      root.render(<EvidencePlayerPage />);
    });

    expect(container.querySelector('[data-testid="evidence-not-found"]')).toBeTruthy();
    expect(container.textContent).toContain("Evidence not found");
    expect(container.querySelector("video")).toBeNull();
  });

  it("shows an error state on 401", async () => {
    useEvidenceMock.mockReturnValue(
      hookValue({
        error: new EvidenceApiError(401, "Unauthorized"),
      }),
    );

    await act(async () => {
      root.render(<EvidencePlayerPage />);
    });

    expect(container.querySelector('[data-testid="evidence-unauthorized"]')).toBeTruthy();
    expect(container.textContent).toContain("Sign in required");
    expect(container.querySelector("video")).toBeNull();
  });
});
