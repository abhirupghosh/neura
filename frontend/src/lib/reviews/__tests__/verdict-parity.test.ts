/**
 * The backend derives the same verdict (`src/neura/reviews/verdict.py`, used by the review MCP).
 * Both sides run these fixtures; `tests/reviews/test_verdict_parity.py` is the Python half.
 */
import { describe, expect, it } from "vitest";

import fixtures from "../__fixtures__/verdict-cases.json";
import { deriveVerdict, type VerdictInput } from "../verdict";

interface Case {
  name: string;
  input: VerdictInput;
  expected: { kind: string; label: string; short: string; reason: string };
}

const cases = (fixtures as unknown as { cases: Case[] }).cases;

describe("verdict parity with the backend", () => {
  it("has cases", () => {
    expect(cases.length).toBeGreaterThan(10);
  });

  it.each(cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const v = deriveVerdict(c.input);
    expect({ kind: v.kind, label: v.label, short: v.short, reason: v.reason }).toEqual(c.expected);
  });
});
