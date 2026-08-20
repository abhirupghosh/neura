import { describe, expect, it } from "vitest";

import {
  computeFit,
  flattenFiles,
  forestFromHotspots,
  layoutForest,
  towerHeight,
  type SpaceForest,
} from "./space-layout";

const forest: SpaceForest = {
  burst_gap_seconds: 90,
  files: 2,
  memory_files: 1,
  code: {
    name: "code",
    path: "",
    kind: "dir",
    weight: 3,
    bursts: 3,
    sessions: 1,
    reads: 1,
    edits: 2,
    injects: 0,
    writes: 0,
    children: [
      {
        name: "src",
        path: "src",
        kind: "dir",
        weight: 3,
        bursts: 3,
        sessions: 1,
        reads: 1,
        edits: 2,
        injects: 0,
        writes: 0,
        children: [
          {
            name: "main.py",
            path: "src/main.py",
            kind: "file",
            weight: 2,
            bursts: 2,
            sessions: 1,
            reads: 0,
            edits: 2,
            injects: 0,
            writes: 0,
            children: [],
          },
        ],
      },
    ],
  },
  memory: {
    name: "memory",
    path: "",
    kind: "dir",
    weight: 1,
    bursts: 1,
    sessions: 1,
    reads: 0,
    edits: 0,
    injects: 1,
    writes: 0,
    children: [
      {
        name: "MEMORY.md",
        path: "MEMORY.md",
        kind: "file",
        weight: 1,
        bursts: 1,
        sessions: 1,
        reads: 0,
        edits: 0,
        injects: 1,
        writes: 0,
        children: [],
      },
    ],
  },
};

describe("space layout", () => {
  it("puts code and memory on separate islands", () => {
    const boxes = layoutForest(forest);
    const files = boxes.filter((box) => box.kind === "file");
    expect(files.some((box) => box.island === "code" && box.path === "src/main.py")).toBe(true);
    expect(files.some((box) => box.island === "memory" && box.name === "MEMORY.md")).toBe(true);
    const code = files.find((box) => box.island === "code")!;
    const memory = files.find((box) => box.island === "memory")!;
    expect(code.x + code.w).toBeLessThan(memory.x);
  });

  it("makes repeated bursts taller than a single burst", () => {
    expect(towerHeight(3)).toBeGreaterThan(towerHeight(1));
  });

  it("builds a city from file hotspot chips when /space is empty", () => {
    const built = forestFromHotspots([
      { path_rel: "docs/seo-geo-playbook-2026-08-16.md", access: "write", n: 2 },
      { path_rel: "app/app/[[...slug]]/page.tsx", access: "edit", n: 4 },
    ]);
    expect(built.files).toBe(2);
    const names = flattenFiles(built.code).map((file) => file.path);
    expect(names).toContain("docs/seo-geo-playbook-2026-08-16.md");
    expect(names).toContain("app/app/[[...slug]]/page.tsx");
    const boxes = layoutForest(built);
    expect(boxes.some((box) => box.path.includes("[[...slug]]"))).toBe(true);
  });

  it("keeps a heavy forest on a compact island and fits the canvas", () => {
    const heavy: SpaceForest = {
      ...forest,
      files: 40,
      code: { ...forest.code, weight: 400, bursts: 400 },
    };
    const boxes = layoutForest(heavy);
    const minX = Math.min(...boxes.map((box) => box.x));
    const maxX = Math.max(...boxes.map((box) => box.x + box.w));
    expect(maxX - minX).toBeLessThan(12);
    const fit = computeFit(boxes, -0.62, 0.52, 800, 420, 1);
    const xs = boxes.flatMap((box) => [box.x, box.x + box.w]);
    expect(fit.scale).toBeGreaterThan(20);
    expect(xs.every((x) => Number.isFinite(x))).toBe(true);
  });
});
