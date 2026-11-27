import { describe, expect, it } from "vitest";

import { inboxRefreshInterval } from "./use-review-data";

describe("inboxRefreshInterval", () => {
  it("does not throw when the payload has no items array", () => {
    expect(inboxRefreshInterval(undefined)).toBeGreaterThan(0);
    expect(inboxRefreshInterval({})).toBeGreaterThan(0);
  });

  it("polls faster while a review is still running", () => {
    const idle = inboxRefreshInterval({ items: [{ run_status: "done" }] });
    const live = inboxRefreshInterval({ items: [{ run_status: "running" }] });
    expect(live).toBeLessThan(idle);
  });
});
