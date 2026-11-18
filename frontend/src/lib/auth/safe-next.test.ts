import { describe, expect, it } from "vitest";
import {
  DEFAULT_AFTER_LOGIN,
  destinationAfterLogin,
  safeNextPath,
} from "./safe-next";

describe("safeNextPath", () => {
  it("keeps same-origin relative paths and query strings", () => {
    expect(safeNextPath("/settings")).toBe("/settings");
    expect(safeNextPath("/settings?tab=github")).toBe("/settings?tab=github");
  });

  it("rejects open redirects and login loops", () => {
    expect(safeNextPath(null)).toBe(DEFAULT_AFTER_LOGIN);
    expect(safeNextPath("https://evil.example/phish")).toBe(DEFAULT_AFTER_LOGIN);
    expect(safeNextPath("//evil.example")).toBe(DEFAULT_AFTER_LOGIN);
    expect(safeNextPath("/\\evil.example")).toBe(DEFAULT_AFTER_LOGIN);
    expect(safeNextPath("/login")).toBe(DEFAULT_AFTER_LOGIN);
    expect(safeNextPath("/login?next=/settings")).toBe(DEFAULT_AFTER_LOGIN);
  });
});

describe("destinationAfterLogin", () => {
  it("preserves identity_pending on the settings complete hop", () => {
    expect(destinationAfterLogin("?next=/settings", "#identity_pending=tok")).toBe(
      "/settings#identity_pending=tok",
    );
  });

  it("preserves github_user_pending on the settings complete hop", () => {
    expect(destinationAfterLogin("?next=/settings", "#github_user_pending=tok")).toBe(
      "/settings#github_user_pending=tok",
    );
  });

  it("falls back to /projects when next is missing", () => {
    expect(destinationAfterLogin("", "")).toBe(DEFAULT_AFTER_LOGIN);
  });
});
