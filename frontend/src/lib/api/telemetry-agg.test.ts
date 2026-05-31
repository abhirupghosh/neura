/**
 * Telemetry-agg URL builder + error class tests (NEURA-652).
 *
 * Exercising `buildAggUrl` deterministically without standing up
 * an MSW server — the URL contract is the surface the page
 * actually depends on (SWR cache keys, share-link round-trips).
 */

import { describe, expect, it } from "vitest";

import { TelemetryAggApiError, buildAggUrl } from "./telemetry-agg";

describe("buildAggUrl", () => {
  it("returns the bare endpoint when no params are passed", () => {
    expect(buildAggUrl("sessions", {})).toBe("/api/proxy/telemetry/agg/sessions");
  });

  it("emits keys in a deterministic order", () => {
    // The SWR cache uses the URL as a key — same input, same string.
    const url1 = buildAggUrl("tools", {
      bucket: "day",
      from: "2026-05-24T00:00:00Z",
      to: "2026-05-31T00:00:00Z",
      user_id: "u-1",
      repo_name: "neura",
      group_by: "tool",
      limit: 500,
    });
    const url2 = buildAggUrl("tools", {
      bucket: "day",
      from: "2026-05-24T00:00:00Z",
      to: "2026-05-31T00:00:00Z",
      user_id: "u-1",
      repo_name: "neura",
      group_by: "tool",
      limit: 500,
    });
    expect(url1).toBe(url2);
  });

  it("omits undefined params (no `key=undefined` in the URL)", () => {
    const url = buildAggUrl("sessions", { bucket: "day" });
    expect(url).not.toContain("user_id=");
    expect(url).not.toContain("repo_name=");
    expect(url).toContain("bucket=day");
  });

  it("URL-encodes user_id values", () => {
    const url = buildAggUrl("sessions", { user_id: "u+abc/def" });
    expect(url).toContain("user_id=u%2Babc%2Fdef");
  });
});

describe("TelemetryAggApiError", () => {
  it("preserves status + message", () => {
    const err = new TelemetryAggApiError(503, "service unavailable");
    expect(err.status).toBe(503);
    expect(err.message).toBe("service unavailable");
    expect(err.name).toBe("TelemetryAggApiError");
    expect(err instanceof Error).toBe(true);
  });
});
