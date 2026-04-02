import { describe, expect, test } from "bun:test";

import { getMagicLinkFrontendOrigin, isTrustedOrigin } from "./origin";

describe("isTrustedOrigin", () => {
  test("allows multi-label Railway preview hosts", () => {
    expect(
      isTrustedOrigin(
        "https://neura-frontend-pr-41.up.railway.app",
        ["https://*.railway.app"]
      )
    ).toBe(true);
  });
});

describe("getMagicLinkFrontendOrigin", () => {
  test("prefers an absolute callbackURL origin", () => {
    const magicLinkUrl =
      "https://neura.abhirupghosh.com/api/auth/callback/magic-link" +
      "?token=abc123&callbackURL=" +
      encodeURIComponent("https://neura-frontend-pr-41.up.railway.app/memories");

    expect(
      getMagicLinkFrontendOrigin(magicLinkUrl, "", ["https://*.railway.app"])
    ).toBe("https://neura-frontend-pr-41.up.railway.app");
  });

  test("falls back to the forwarded origin when callbackURL is relative", () => {
    const magicLinkUrl =
      "https://neura.abhirupghosh.com/api/auth/callback/magic-link?token=abc123&callbackURL=%2Fmemories";

    expect(
      getMagicLinkFrontendOrigin(
        magicLinkUrl,
        "https://neura-frontend-pr-41.up.railway.app",
        ["https://*.railway.app"]
      )
    ).toBe("https://neura-frontend-pr-41.up.railway.app");
  });

  test("ignores an untrusted callbackURL origin", () => {
    const magicLinkUrl =
      "https://neura.abhirupghosh.com/api/auth/callback/magic-link" +
      "?token=abc123&callbackURL=" +
      encodeURIComponent("https://evil.example.com/memories");

    expect(
      getMagicLinkFrontendOrigin(
        magicLinkUrl,
        "https://neura-frontend-pr-41.up.railway.app",
        ["https://*.railway.app"]
      )
    ).toBe("https://neura-frontend-pr-41.up.railway.app");
  });
});
