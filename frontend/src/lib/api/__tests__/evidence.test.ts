import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  EVIDENCE_PENDING_POLL_MS,
  evidenceAnchorId,
  evidenceDisplayTitle,
  evidenceMediaPath,
  evidencePath,
  evidenceRefreshInterval,
  getEvidence,
  resolveEvidenceMediaKind,
  type EvidenceDetail,
} from "../evidence";

function detail(overrides: Partial<EvidenceDetail> = {}): EvidenceDetail {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    kind: "video",
    status: "ready",
    title: "Login clip",
    filename: "clip.webm",
    content_type: "video/webm",
    size_bytes: 128,
    metadata: { media_kind: "video" },
    player_url: "https://neura.abhirupghosh.com/evidence/11111111-1111-1111-1111-111111111111",
    attachments: [],
    transcode: { status: "pending" },
    created_at: "2026-08-13T00:00:00Z",
    ...overrides,
  };
}

describe("evidenceRefreshInterval", () => {
  it("polls only while transcode is pending", () => {
    expect(evidenceRefreshInterval(detail({ transcode: { status: "pending" } }))).toBe(
      EVIDENCE_PENDING_POLL_MS,
    );
    expect(evidenceRefreshInterval(detail({ transcode: { status: "ready" } }))).toBe(0);
    expect(evidenceRefreshInterval(detail({ transcode: null }))).toBe(0);
    expect(evidenceRefreshInterval(undefined)).toBe(0);
  });
});

describe("evidence paths", () => {
  it("routes metadata and media through the Next proxy", () => {
    const id = "11111111-1111-1111-1111-111111111111";
    expect(evidencePath(id)).toBe(`/api/proxy/evidence/${id}`);
    expect(evidenceMediaPath(id)).toBe(`/api/proxy/evidence/${id}/media`);
    expect(evidenceMediaPath(id, "ready")).toBe(`/api/proxy/evidence/${id}/media?v=ready`);
    expect(evidenceMediaPath(id)).not.toMatch(/r2|cloudflare|amazonaws/i);
  });

  it("encodes the evidence id", () => {
    expect(evidencePath("a/b")).toBe("/api/proxy/evidence/a%2Fb");
  });
});

describe("getEvidence", () => {
  let fetchSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(detail()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  it("fetches GET /api/proxy/evidence/{id}", async () => {
    const id = "11111111-1111-1111-1111-111111111111";
    const row = await getEvidence(id);
    expect(row.filename).toBe("clip.webm");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url] = fetchSpy.mock.calls[0] ?? [];
    expect(String(url)).toBe(`/api/proxy/evidence/${id}`);
  });
});

describe("evidenceDisplayTitle", () => {
  it("prefers title, then metadata.title, then filename", () => {
    expect(evidenceDisplayTitle(detail({ title: "  Clip  " }))).toBe("Clip");
    expect(
      evidenceDisplayTitle(detail({ title: null, metadata: { title: "From meta" } })),
    ).toBe("From meta");
    expect(evidenceDisplayTitle(detail({ title: null, metadata: {} }))).toBe("clip.webm");
  });
});

describe("evidenceAnchorId", () => {
  it("strips the pr-evidence- prefix so hash links match the uuid", () => {
    expect(evidenceAnchorId("pr-evidence-11111111-1111-1111-1111-111111111111")).toBe(
      "evidence-11111111-1111-1111-1111-111111111111",
    );
    expect(evidenceAnchorId("11111111-1111-1111-1111-111111111111")).toBe(
      "evidence-11111111-1111-1111-1111-111111111111",
    );
  });
});

describe("resolveEvidenceMediaKind", () => {
  it("honors an explicit media_kind", () => {
    expect(resolveEvidenceMediaKind({ media_kind: "image", content_type: "video/mp4" })).toBe(
      "image",
    );
    expect(resolveEvidenceMediaKind({ media_kind: "video" })).toBe("video");
  });

  it("maps jpeg/jpg/webp content types to image and mp4 to video", () => {
    expect(resolveEvidenceMediaKind({ content_type: "image/jpeg" })).toBe("image");
    expect(resolveEvidenceMediaKind({ content_type: "image/jpg" })).toBe("image");
    expect(resolveEvidenceMediaKind({ content_type: "image/webp; charset=binary" })).toBe(
      "image",
    );
    expect(resolveEvidenceMediaKind({ content_type: "video/mp4" })).toBe("video");
    expect(resolveEvidenceMediaKind({ content_type: "image/png" })).toBe("image");
    expect(resolveEvidenceMediaKind({ content_type: "video/webm" })).toBe("video");
  });

  it("falls back to filename and URL extensions", () => {
    expect(resolveEvidenceMediaKind({ filename: "shot.jpeg" })).toBe("image");
    expect(resolveEvidenceMediaKind({ filename: "shot.jpg" })).toBe("image");
    expect(resolveEvidenceMediaKind({ url: "https://cdn.example/a.webp?x=1" })).toBe("image");
    expect(resolveEvidenceMediaKind({ url: "/media/run.mp4" })).toBe("video");
    expect(resolveEvidenceMediaKind({ filename: "run.webm" })).toBe("video");
    expect(resolveEvidenceMediaKind({ filename: "notes.json" })).toBe(null);
  });
});
