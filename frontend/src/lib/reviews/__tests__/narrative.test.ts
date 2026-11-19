import { describe, expect, it } from "vitest";

import type { NarrativeDiagram, ReviewNarrative } from "@/lib/api/reviews";
import example from "../__fixtures__/narrative-example.json";
import { changeScope, hasTour, layoutDiagram, narrativeView, tourSteps } from "../narrative";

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
