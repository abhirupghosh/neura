/**
 * Coverage for the Storybook URL helpers introduced/refactored in
 * NEURA-547. The shared resolver feeds three rendition sites (hero
 * header, hero mobile fallback, slug-header) so each input shape lives
 * in one matrix here.
 */
import { describe, it, expect } from "vitest";

import {
  buildStorybookCanonicalUrl,
  buildStorybookIframeUrl,
  deriveStoryId,
  resolveStoryId,
} from "../storybook-id";
import type { DSComponent } from "@/lib/design-system/types";

function makeComponent(overrides: Partial<DSComponent>): DSComponent {
  return {
    // Only the fields touched by resolveStoryId really matter; everything
    // else is filler so the type checks.
    id: "00000000-0000-0000-0000-000000000000",
    slug: "test-button",
    name: "Test Button",
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "approved",
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: null,
    category: "ui" as DSComponent["category"],
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: null,
    ...overrides,
  };
}

describe("resolveStoryId", () => {
  it("extracts the id from a Chromatic ?path=/story/ URL", () => {
    const c = makeComponent({
      storybook_ref:
        "https://example.chromatic.com/?path=/story/ui-button--primary",
    });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("extracts the id from a Storybook iframe ?id= URL", () => {
    const c = makeComponent({
      storybook_ref:
        "https://example.chromatic.com/iframe.html?id=ui-badge--primary&viewMode=story",
    });
    expect(resolveStoryId(c)).toBe("ui-badge--primary");
  });

  it("lowercases mixed-case ids from URLs", () => {
    const c = makeComponent({
      storybook_ref: "https://x.chromatic.com/?path=/story/UI-Button--Primary",
    });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("accepts a bare story id (no URL)", () => {
    const c = makeComponent({ storybook_ref: "ui-button--primary" });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("lowercases a bare story id", () => {
    const c = makeComponent({ storybook_ref: "UI-Button--Primary" });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("rejects a bare string missing the -- separator", () => {
    // Falls through to component_path; with no path either, returns null.
    const c = makeComponent({ storybook_ref: "ui-button" });
    expect(resolveStoryId(c)).toBeNull();
  });

  it("falls back to deriveStoryId when storybook_ref is null", () => {
    const c = makeComponent({
      storybook_ref: null,
      component_path: "components/ui/button.tsx",
    });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("falls back to deriveStoryId when storybook_ref is empty", () => {
    const c = makeComponent({
      storybook_ref: "   ",
      component_path: "src/components/ui/badge.tsx",
    });
    expect(resolveStoryId(c)).toBe("ui-badge--primary");
  });

  it("falls back when URL has no recognisable story param", () => {
    const c = makeComponent({
      storybook_ref: "https://example.chromatic.com/?foo=bar",
      component_path: "components/ui/card.tsx",
    });
    expect(resolveStoryId(c)).toBe("ui-card--primary");
  });

  it("returns null when nothing resolves", () => {
    const c = makeComponent({ storybook_ref: null, component_path: null });
    expect(resolveStoryId(c)).toBeNull();
  });

  it("survives a path with trailing slashes", () => {
    const c = makeComponent({
      storybook_ref: "https://x.chromatic.com/?path=/story/ui-button--primary/",
    });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("parses a relative ?path= query-string ref (no host)", () => {
    const c = makeComponent({
      storybook_ref: "?path=/story/ui-button--primary",
    });
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });

  it("parses a relative ?id= query-string ref (no host)", () => {
    const c = makeComponent({
      storybook_ref: "?id=ui-badge--default",
    });
    expect(resolveStoryId(c)).toBe("ui-badge--default");
  });

  it("does NOT misread a URL-shaped ref as a bare id", () => {
    // Regression: previously `normaliseBareId` accepted any string
    // containing `--`, so a relative ref like `?path=/story/ui-button--primary`
    // was returned verbatim and produced a broken iframe URL.
    const c = makeComponent({
      storybook_ref: "?path=/story/ui-button--primary",
      component_path: null,
    });
    expect(resolveStoryId(c)).not.toContain("?");
    expect(resolveStoryId(c)).not.toContain("/");
    expect(resolveStoryId(c)).toBe("ui-button--primary");
  });
});

describe("buildStorybookIframeUrl", () => {
  it("returns null when base is missing", () => {
    expect(buildStorybookIframeUrl(null, "ui-button--primary")).toBeNull();
  });

  it("returns null when story id is missing", () => {
    expect(buildStorybookIframeUrl("https://x.chromatic.com", null)).toBeNull();
  });

  it("composes iframe URL with trailing slash on base", () => {
    expect(
      buildStorybookIframeUrl("https://x.chromatic.com/", "ui-button--primary"),
    ).toBe(
      "https://x.chromatic.com/iframe.html?id=ui-button--primary&viewMode=story",
    );
  });

  it("strips an iframe suffix off the base before composing", () => {
    expect(
      buildStorybookIframeUrl(
        "https://x.chromatic.com/iframe.html?id=other--story",
        "ui-button--primary",
      ),
    ).toBe(
      "https://x.chromatic.com/iframe.html?id=ui-button--primary&viewMode=story",
    );
  });
});

describe("buildStorybookCanonicalUrl", () => {
  it("returns null when base is missing", () => {
    expect(buildStorybookCanonicalUrl(null, "ui-button--primary")).toBeNull();
  });

  it("returns null when story id is missing", () => {
    expect(
      buildStorybookCanonicalUrl("https://x.chromatic.com", null),
    ).toBeNull();
  });

  it("composes the canonical /?path=/story/ URL", () => {
    expect(
      buildStorybookCanonicalUrl(
        "https://x.chromatic.com",
        "ui-button--primary",
      ),
    ).toBe("https://x.chromatic.com/?path=/story/ui-button--primary");
  });

  it("handles a base with a trailing slash", () => {
    expect(
      buildStorybookCanonicalUrl(
        "https://x.chromatic.com/",
        "ui-button--primary",
      ),
    ).toBe("https://x.chromatic.com/?path=/story/ui-button--primary");
  });

  it("strips an iframe suffix off the base before composing", () => {
    expect(
      buildStorybookCanonicalUrl(
        "https://x.chromatic.com/iframe.html?id=other--story&viewMode=story",
        "ui-button--primary",
      ),
    ).toBe("https://x.chromatic.com/?path=/story/ui-button--primary");
  });
});

describe("deriveStoryId", () => {
  // The old behaviour is preserved — quick sanity checks so the refactor
  // doesn't silently regress the path-derivation fallback.
  it("turns components/ui/button.tsx into ui-button--primary", () => {
    expect(deriveStoryId("components/ui/button.tsx")).toBe(
      "ui-button--primary",
    );
  });

  it("returns null for empty input", () => {
    expect(deriveStoryId(null)).toBeNull();
    expect(deriveStoryId("")).toBeNull();
  });
});
