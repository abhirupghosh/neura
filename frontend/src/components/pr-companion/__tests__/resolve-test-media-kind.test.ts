import { describe, expect, it } from "vitest";

import { evidenceAnchorId } from "@/lib/api/evidence";
import type { PrCompanionTestMedia } from "@/lib/types";

import {
  companionVideoSourceType,
  resolveTestMediaKind,
} from "../resolve-test-media-kind";

function item(overrides: Partial<PrCompanionTestMedia> = {}): PrCompanionTestMedia {
  return {
    id: "pr-evidence-11111111-1111-1111-1111-111111111111",
    title: "Browser clip",
    status: "failed",
    caption: "step 4",
    media_url: null,
    content_type: null,
    media_kind: null,
    greptile_score: null,
    sources: [],
    ...overrides,
  };
}

describe("resolveTestMediaKind", () => {
  it("keeps png and webm, and adds jpeg/jpg/webp plus mp4", () => {
    expect(resolveTestMediaKind(item({ content_type: "image/png" }))).toBe("image");
    expect(resolveTestMediaKind(item({ content_type: "image/jpeg" }))).toBe("image");
    expect(resolveTestMediaKind(item({ content_type: "image/jpg" }))).toBe("image");
    expect(resolveTestMediaKind(item({ content_type: "image/webp" }))).toBe("image");
    expect(resolveTestMediaKind(item({ content_type: "video/webm" }))).toBe("video");
    expect(resolveTestMediaKind(item({ content_type: "video/mp4" }))).toBe("video");
  });

  it("classifies by media_url extension when content_type is missing", () => {
    expect(resolveTestMediaKind(item({ media_url: "https://cdn.example/a.jpg" }))).toBe(
      "image",
    );
    expect(resolveTestMediaKind(item({ media_url: "https://cdn.example/a.jpeg" }))).toBe(
      "image",
    );
    expect(resolveTestMediaKind(item({ media_url: "https://cdn.example/a.webp" }))).toBe(
      "image",
    );
    expect(resolveTestMediaKind(item({ media_url: "https://cdn.example/a.mp4" }))).toBe(
      "video",
    );
    expect(resolveTestMediaKind(item({ media_url: "https://cdn.example/a.webm" }))).toBe(
      "video",
    );
    expect(resolveTestMediaKind(item({ media_url: "https://cdn.example/a.json" }))).toBe(
      null,
    );
  });

  it("prefers an explicit media_kind over content type", () => {
    expect(
      resolveTestMediaKind(item({ media_kind: "image", content_type: "video/mp4" })),
    ).toBe("image");
  });
});

describe("companionVideoSourceType", () => {
  it("omits type for webm so Safari can play a transcoded MP4 body", () => {
    expect(companionVideoSourceType("video/webm")).toBeUndefined();
    expect(companionVideoSourceType("video/webm;codecs=vp9")).toBeUndefined();
    expect(companionVideoSourceType(null)).toBeUndefined();
  });

  it("omits type when ready transcode may still serve WebM", () => {
    expect(companionVideoSourceType("video/mp4")).toBeUndefined();
    expect(companionVideoSourceType("video/mp4; codecs=avc1")).toBeUndefined();
  });
});

describe("companion evidence deep-link id", () => {
  it("strips pr-evidence- so #evidence-{id} matches the card", () => {
    expect(evidenceAnchorId(item().id)).toBe(
      "evidence-11111111-1111-1111-1111-111111111111",
    );
  });
});
