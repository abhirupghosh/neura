import { describe, expect, it } from "vitest";

import type { NarrativeDiagram, ReviewNarrative } from "@/lib/api/reviews";
import example from "../__fixtures__/narrative-example.json";
import {
  changeScope,
  hasTour,
  layoutDiagram,
  narrativeKey,
  narrativeView,
  resolveScope,
  sanitizeNarrative,
  tourSteps,
} from "../narrative";

const doc = () => JSON.parse(JSON.stringify(example)) as ReviewNarrative;
const run = (head: string) => ({ head_sha: head }) as never;

describe("narrativeView", () => {
  it("shows a narrative whatever the status says, labelling an older head", () => {
    const n = doc();
    expect(narrativeView({ narrative: n, narrative_status: "ready", run: run(n.head_sha) })).toMatchObject({
      kind: "ready",
      olderHead: null,
      refreshing: false,
    });
    expect(narrativeView({ narrative: n, narrative_status: "pending", run: run("b".repeat(40)) })).toMatchObject({
      kind: "ready",
      olderHead: n.head_sha.slice(0, 12),
      refreshing: true,
    });
  });

  it("compares the narrative with the PR's current head, else the run's", () => {
    const n = doc();
    const a = n.head_sha;
    const b = "c".repeat(40);
    const pr = (head_sha: string) => ({ head_sha }) as never;
    expect(narrativeView({ narrative: n, narrative_status: "ready", run: run(a), pr: pr(b) }).kind).toBe("ready");
    expect(narrativeView({ narrative: n, narrative_status: "ready", run: run(a), pr: pr(b) })).toMatchObject({
      olderHead: a.slice(0, 12),
    });
    expect(narrativeView({ narrative: n, narrative_status: "ready", run: run(b), pr: pr(a) })).toMatchObject({
      olderHead: null,
    });
    expect(narrativeView({ narrative: n, narrative_status: "ready", run: run(b), pr: null })).toMatchObject({
      olderHead: a.slice(0, 12),
    });
  });

  it("falls back to pending or unavailable without a usable narrative", () => {
    expect(narrativeView({ narrative: null, narrative_status: "pending", run: null }).kind).toBe("pending");
    expect(narrativeView({ narrative: null, narrative_status: "failed", run: null }).kind).toBe("unavailable");
    expect(narrativeView({ run: null }).kind).toBe("unavailable");
    expect(narrativeView({ narrative: { head_sha: "x" } as never, narrative_status: "ready", run: null }).kind).toBe(
      "unavailable"
    );
  });
});

describe("tour and scope", () => {
  it("joins tour steps with their behavior change", () => {
    const steps = tourSteps(doc());
    expect(steps.map((s) => s.change?.id)).toEqual(["bc-1", "bc-2", "bc-3"]);
    expect(hasTour({ narrative: { ...doc(), tour: [] } })).toBe(false);
  });

  it("scopes to a change's files then its test files", () => {
    expect(changeScope(doc(), "bc-1")?.paths).toEqual([
      "src/neura_review/runner/mirror_trim.py",
      "tests/runner/test_mirror_trim.py",
    ]);
    expect(changeScope(doc(), "bc-9")).toBeNull();
    expect(changeScope(null, "bc-1")).toBeNull();
  });
});

describe("layoutDiagram", () => {
  it("lays the example out left to right with non-overlapping groups", () => {
    const layout = layoutDiagram(doc().diagram!);
    const x = (id: string) => layout.nodes.find((n) => n.node.id === id)!.x;
    expect(x("full-mirror")).toBeLessThan(x("trim"));
    expect(x("trim")).toBeLessThan(x("launcher"));
    expect(x("launcher")).toBeLessThan(x("bundle"));
    expect(layout.groups.map((g) => g.node.id).sort()).toEqual(["neura", "sandbox"]);
    const [a, b] = layout.groups;
    const overlap = a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
    expect(overlap).toBe(false);
    // Each child sits inside its group.
    for (const n of layout.nodes) {
      const g = layout.groups.find((gr) => gr.node.id === n.node.parent);
      if (!g) continue;
      expect(n.x).toBeGreaterThanOrEqual(g.x);
      expect(n.y).toBeGreaterThanOrEqual(g.y);
      expect(n.x + n.w).toBeLessThanOrEqual(g.x + g.w);
      expect(n.y + n.h).toBeLessThanOrEqual(g.y + g.h);
    }
    expect(layout.edges).toHaveLength(3);
    expect(layout.width).toBeGreaterThan(x("bundle"));
  });

  it("is deterministic and survives cycles, unknown ids and bad parents", () => {
    const d: NarrativeDiagram = {
      nodes: [
        { id: "a", label: "A", kind: "service", focus: false, chips: [] },
        { id: "b", label: "B", kind: "service", focus: false, chips: [], parent: "a" },
        { id: "c", label: "C", kind: "group", focus: false, chips: [], parent: "missing" },
      ],
      edges: [
        { from: "a", to: "b" },
        { from: "b", to: "a" },
        { from: "a", to: "ghost" },
      ],
    };
    const one = layoutDiagram(d);
    expect(layoutDiagram(d)).toEqual(one);
    expect(one.groups).toHaveLength(0);
    expect(one.nodes.map((n) => n.node.id).sort()).toEqual(["a", "b", "c"]);
    expect(one.edges).toHaveLength(2);
  });
});

describe("sanitizeNarrative", () => {
  it("keeps a valid document and returns the same object on every call", () => {
    const n = doc();
    const a = sanitizeNarrative(n);
    expect(a?.behavior_changes).toHaveLength(3);
    expect(a?.diagram?.nodes).toHaveLength(6);
    expect(sanitizeNarrative(n)).toBe(a);
    expect(sanitizeNarrative(a)).toBe(a);
  });

  it("drops bad items, nulls a bad diagram and rejects what cannot be shown", () => {
    const n = doc() as unknown as Record<string, unknown> & ReviewNarrative;
    n.behavior_changes = [n.behavior_changes[0], { id: "bc-9", headline: 3 } as never, null as never];
    n.tour = [null as never, { behavior_change_id: "bc-1", claims: [] } as never, n.tour[0]];
    n.diagram = { nodes: [{ id: "a", label: "A", kind: "ui", focus: true, chips: [1 as never] }], edges: [] };
    const out = sanitizeNarrative(n)!;
    expect(out.behavior_changes.map((c) => c.id)).toEqual(["bc-1"]);
    expect(out.tour).toHaveLength(1);
    expect(out.diagram).toBeNull();

    expect(sanitizeNarrative({ ...doc(), risk: { level: "high", rationale: [1, 2] } })).toBeNull();
    expect(sanitizeNarrative({ ...doc(), behavior_changes: [{ ...doc().behavior_changes[0], files: [] }] })).toBeNull();
    const throwing = Object.defineProperty({}, "head_sha", {
      get() {
        throw new Error("boom");
      },
    });
    expect(sanitizeNarrative(throwing)).toBeNull();
  });
});

describe("resolveScope", () => {
  it("binds a scope only to the narrative it was made for", () => {
    const n = doc();
    const key = narrativeKey(n);
    expect(key).toBe("sr-example-27");
    expect(resolveScope(n, null, null)).toEqual({ scope: null, cleared: false });
    expect(resolveScope(n, "bc-2", key).scope?.paths).toEqual(["src/neura_review/runner/bundle.py"]);
    // The narrative was replaced while polling: bc-2 now means something else.
    expect(resolveScope({ ...doc(), run_id: "sr-example-28" }, "bc-2", key)).toEqual({ scope: null, cleared: true });
    expect(resolveScope(n, "bc-2", null).cleared).toBe(true);
    expect(resolveScope(n, "bc-9", key).cleared).toBe(true);
    expect(resolveScope(null, "bc-1", key).cleared).toBe(true);
  });
});
