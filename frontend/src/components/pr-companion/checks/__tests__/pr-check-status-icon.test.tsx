/**
 * Coverage for the (status, conclusion) → icon variant map.
 *
 * We test the pure resolver instead of mounting the component so the
 * test stays simple — happy-dom is fine for this and we don't need a
 * full testing-library setup. The component renders a wrapper that
 * forwards the variant to a Lucide icon; if the resolver is correct,
 * the wrapper is correct by construction.
 */
import { describe, expect, it } from "vitest";

import { resolveCheckIconVariant } from "../pr-check-status-icon";

describe("resolveCheckIconVariant", () => {
  it("maps in_progress to a spinning amber icon", () => {
    const v = resolveCheckIconVariant("in_progress", null);
    expect(v.state).toBe("in_progress");
    expect(v.colorClass).toContain("amber");
    expect(v.spin).toBe(true);
    expect(v.ariaLabel).toBe("In progress");
  });

  it("maps queued to a gray clock", () => {
    const v = resolveCheckIconVariant("queued", null);
    expect(v.state).toBe("queued");
    expect(v.colorClass).toContain("muted");
    expect(v.spin).toBeFalsy();
  });

  it("maps completed/success to a green check", () => {
    const v = resolveCheckIconVariant("completed", "success");
    expect(v.state).toBe("success");
    expect(v.colorClass).toContain("emerald");
    expect(v.ariaLabel).toBe("Success");
  });

  it("maps completed/failure and timed_out to red x", () => {
    const failure = resolveCheckIconVariant("completed", "failure");
    expect(failure.state).toBe("failure");
    expect(failure.colorClass).toContain("red");

    const timedOut = resolveCheckIconVariant("completed", "timed_out");
    expect(timedOut.state).toBe("timed_out");
    expect(timedOut.colorClass).toContain("red");
    expect(timedOut.ariaLabel).toBe("Timed out");
  });

  it("maps action_required to an amber warning", () => {
    const v = resolveCheckIconVariant("completed", "action_required");
    expect(v.state).toBe("action_required");
    expect(v.colorClass).toContain("amber");
    expect(v.ariaLabel).toBe("Action required");
  });

  it("maps cancelled and stale to a gray slash", () => {
    expect(resolveCheckIconVariant("completed", "cancelled").state).toBe(
      "cancelled"
    );
    expect(resolveCheckIconVariant("completed", "stale").state).toBe("stale");
  });

  it("maps neutral and skipped to a gray dash", () => {
    expect(resolveCheckIconVariant("completed", "neutral").state).toBe(
      "neutral"
    );
    expect(resolveCheckIconVariant("completed", "skipped").state).toBe(
      "skipped"
    );
  });

  it("maps a completed run with null conclusion to unknown (forward-compat)", () => {
    const v = resolveCheckIconVariant("completed", null);
    expect(v.state).toBe("unknown");
    expect(v.ariaLabel).toBe("Unknown");
  });
});
