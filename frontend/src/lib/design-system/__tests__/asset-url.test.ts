import { describe, expect, it } from "vitest";

import { rewriteAssetUrl } from "@/lib/design-system/asset-url";

describe("rewriteAssetUrl", () => {
  it("rewrites /static/prototypes/ to /api/static/prototypes/", () => {
    expect(rewriteAssetUrl("/static/prototypes/abc/v0.png")).toBe(
      "/api/static/prototypes/abc/v0.png",
    );
  });

  it("is idempotent — already-proxied URLs pass through unchanged", () => {
    expect(rewriteAssetUrl("/api/static/prototypes/abc/v0.png")).toBe(
      "/api/static/prototypes/abc/v0.png",
    );
  });

  it("leaves absolute URLs unchanged (future S3/R2 backends)", () => {
    expect(rewriteAssetUrl("https://r2.example.com/proto/v0.png")).toBe(
      "https://r2.example.com/proto/v0.png",
    );
    expect(rewriteAssetUrl("http://localhost:7892/static/prototypes/v0.png")).toBe(
      "http://localhost:7892/static/prototypes/v0.png",
    );
  });

  it("passes null and undefined through (caller branches on missingness)", () => {
    expect(rewriteAssetUrl(null)).toBeNull();
    expect(rewriteAssetUrl(undefined)).toBeUndefined();
  });

  it("leaves unrelated paths untouched", () => {
    expect(rewriteAssetUrl("/images/foo.png")).toBe("/images/foo.png");
    expect(rewriteAssetUrl("/api/proxy/design-system/components")).toBe(
      "/api/proxy/design-system/components",
    );
  });

  it("preserves nested directories under the prefix", () => {
    expect(
      rewriteAssetUrl("/static/prototypes/runs/2026-05-18/v3.thumb.png"),
    ).toBe("/api/static/prototypes/runs/2026-05-18/v3.thumb.png");
  });
});
