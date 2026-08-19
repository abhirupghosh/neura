/** Layout a telemetry space tree as isometric city blocks. */

export interface SpaceNode {
  name: string;
  path: string;
  kind: "dir" | "file";
  weight: number;
  bursts: number;
  sessions: number;
  reads: number;
  edits: number;
  injects: number;
  writes: number;
  children: SpaceNode[];
}

export interface SpaceForest {
  burst_gap_seconds: number;
  files: number;
  memory_files: number;
  code: SpaceNode;
  memory: SpaceNode;
}

export interface CityBox {
  path: string;
  name: string;
  kind: "dir" | "file";
  island: "code" | "memory";
  x: number;
  y: number;
  z: number;
  w: number;
  d: number;
  h: number;
  weight: number;
  bursts: number;
  sessions: number;
  reads: number;
  edits: number;
  injects: number;
  writes: number;
}

const MIN_SPAN = 0.55;

export function towerHeight(weight: number): number {
  if (weight <= 0) return 0.18;
  return 0.28 + Math.log2(1 + weight) * 0.72;
}

function footprint(node: SpaceNode): number {
  return Math.max(MIN_SPAN, Math.sqrt(Math.max(node.weight, 0.25)));
}

function layoutNode(
  node: SpaceNode,
  island: "code" | "memory",
  x: number,
  z: number,
  w: number,
  d: number,
  y: number,
  out: CityBox[],
): void {
  const isFile = node.kind === "file" && node.children.length === 0;
  const h = isFile ? towerHeight(node.weight) : 0.14;
  out.push({
    path: node.path || node.name,
    name: node.name,
    kind: isFile ? "file" : "dir",
    island,
    x,
    y,
    z,
    w,
    d,
    h,
    weight: node.weight,
    bursts: node.bursts,
    sessions: node.sessions,
    reads: node.reads,
    edits: node.edits,
    injects: node.injects,
    writes: node.writes,
  });
  if (isFile || node.children.length === 0) return;

  const pad = 0.08;
  const innerX = x + pad;
  const innerZ = z + pad;
  const innerW = Math.max(MIN_SPAN, w - pad * 2);
  const innerD = Math.max(MIN_SPAN, d - pad * 2);
  const total = node.children.reduce((sum, child) => sum + footprint(child), 0) || 1;
  const vertical = innerD >= innerW;
  let cursor = 0;
  for (const child of node.children) {
    const share = footprint(child) / total;
    if (vertical) {
      const span = innerD * share;
      layoutNode(child, island, innerX, innerZ + cursor, innerW, Math.max(MIN_SPAN, span), y + h, out);
      cursor += span;
    } else {
      const span = innerW * share;
      layoutNode(child, island, innerX + cursor, innerZ, Math.max(MIN_SPAN, span), innerD, y + h, out);
      cursor += span;
    }
  }
}

export function layoutForest(forest: SpaceForest): CityBox[] {
  const boxes: CityBox[] = [];
  const codeSpan = Math.max(3.2, footprint(forest.code) * 2.4);
  const memSpan = Math.max(2.4, footprint(forest.memory) * 2.2);
  layoutNode(forest.code, "code", -codeSpan - 0.6, -codeSpan / 2, codeSpan, codeSpan, 0, boxes);
  layoutNode(forest.memory, "memory", 0.8, -memSpan / 2, memSpan, memSpan, 0, boxes);
  return boxes;
}

export function boxColor(box: CityBox, hover: boolean): { top: string; left: string; right: string } {
  const total = box.reads + box.edits + box.injects + box.writes || 1;
  const inject = box.injects / total;
  const edit = (box.edits + box.writes) / total;
  let hue = 198;
  let sat = 42;
  let lit = box.kind === "dir" ? 18 : 28 + Math.min(28, box.weight * 4);
  if (box.island === "memory") {
    hue = 46;
    sat = 55;
  }
  if (inject > 0.4) {
    hue = 46;
    sat = 70;
  } else if (edit > 0.45) {
    hue = box.island === "memory" ? 28 : 330;
    sat = 58;
  }
  if (hover) lit = Math.min(72, lit + 16);
  const top = `hsl(${hue} ${sat}% ${lit + 8}%)`;
  const left = `hsl(${hue} ${sat - 8}% ${lit - 6}%)`;
  const right = `hsl(${hue} ${sat - 4}% ${lit - 12}%)`;
  return { top, left, right };
}
