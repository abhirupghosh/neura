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
  // Cap island size so a busy session/repo is not laid out off-canvas.
  const codeSpan = Math.min(5.4, Math.max(3.2, footprint(forest.code) * 1.35));
  const memSpan = Math.min(4.2, Math.max(2.4, footprint(forest.memory) * 1.25));
  layoutNode(forest.code, "code", -codeSpan - 0.55, -codeSpan / 2, codeSpan, codeSpan, 0, boxes);
  layoutNode(forest.memory, "memory", 0.55, -memSpan / 2, memSpan, memSpan, 0, boxes);
  return boxes;
}

export function worldProject(
  x: number,
  y: number,
  z: number,
  yaw: number,
  pitch: number,
): [number, number, number] {
  const cos = Math.cos(yaw);
  const sin = Math.sin(yaw);
  const xr = x * cos - z * sin;
  const zr = x * sin + z * cos;
  const cp = Math.cos(pitch);
  const sp = Math.sin(pitch);
  const yp = y * cp - zr * sp;
  const zp = y * sp + zr * cp;
  const persp = 520 / (520 + zp * 18);
  return [xr * persp, yp * persp, zp];
}

function boxCorners(box: CityBox): [number, number, number][] {
  const x1 = box.x + box.w;
  const z1 = box.z + box.d;
  const y1 = box.y + box.h;
  return [
    [box.x, box.y, box.z],
    [x1, box.y, box.z],
    [box.x, box.y, z1],
    [x1, box.y, z1],
    [box.x, y1, box.z],
    [x1, y1, box.z],
    [box.x, y1, z1],
    [x1, y1, z1],
  ];
}

export function computeFit(
  boxes: CityBox[],
  yaw: number,
  pitch: number,
  width: number,
  height: number,
  zoom = 1,
): { scale: number; cx: number; cy: number } {
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  const source = boxes.length > 0 ? boxes : [{ x: -4, y: 0, z: -4, w: 8, d: 8, h: 1 } as CityBox];
  for (const box of source) {
    for (const [x, y, z] of boxCorners(box)) {
      const [wx, wy] = worldProject(x, y, z, yaw, pitch);
      minX = Math.min(minX, wx);
      maxX = Math.max(maxX, wx);
      minY = Math.min(minY, wy);
      maxY = Math.max(maxY, wy);
    }
  }
  const bw = Math.max(0.001, maxX - minX);
  const bh = Math.max(0.001, maxY - minY);
  const scale = Math.min((width * 0.9) / bw, (height * 0.82) / bh) * zoom;
  const mx = (minX + maxX) / 2;
  const my = (minY + maxY) / 2;
  return {
    scale,
    cx: width / 2 - mx * scale,
    cy: height / 2 + my * scale,
  };
}

export function emptyForest(): SpaceForest {
  const dir = (name: string): SpaceNode => ({
    name,
    path: "",
    kind: "dir",
    weight: 0,
    bursts: 0,
    sessions: 0,
    reads: 0,
    edits: 0,
    injects: 0,
    writes: 0,
    children: [],
  });
  return {
    burst_gap_seconds: 90,
    files: 0,
    memory_files: 0,
    code: dir("code"),
    memory: dir("memory"),
  };
}

export function forestFromHotspots(
  files: { path_rel: string; access: string; n: number }[],
): SpaceForest {
  const forest = emptyForest();
  const seen = new Set<string>();
  for (const file of files) {
    const locator = file.path_rel.replace(/\\/g, "/").replace(/^\/+/, "");
    if (!locator || seen.has(locator)) continue;
    seen.add(locator);
    const n = Math.max(1, file.n || 1);
    const stats = {
      weight: n,
      bursts: 1,
      sessions: 1,
      reads: file.access === "read" || file.access === "search" ? n : 0,
      edits: file.access === "edit" || file.access === "patch" ? n : 0,
      injects: file.access === "inject" ? n : 0,
      writes: file.access === "write" || file.access === "create" ? n : 0,
    };
    insertPath(forest.code, locator, stats);
  }
  forest.files = seen.size;
  rollup(forest.code);
  return forest;
}

function insertPath(
  root: SpaceNode,
  locator: string,
  stats: {
    weight: number;
    bursts: number;
    sessions: number;
    reads: number;
    edits: number;
    injects: number;
    writes: number;
  },
) {
  const parts = locator.split("/").filter(Boolean);
  let node = root;
  const prefix: string[] = [];
  parts.forEach((part, index) => {
    prefix.push(part);
    const path = prefix.join("/");
    const isLeaf = index === parts.length - 1;
    let child = node.children.find((item) => item.name === part);
    if (!child) {
      child = {
        name: part,
        path,
        kind: isLeaf ? "file" : "dir",
        weight: 0,
        bursts: 0,
        sessions: 0,
        reads: 0,
        edits: 0,
        injects: 0,
        writes: 0,
        children: [],
      };
      node.children.push(child);
    }
    if (isLeaf) {
      child.kind = "file";
      child.weight = stats.weight;
      child.bursts = stats.bursts;
      child.sessions = stats.sessions;
      child.reads = stats.reads;
      child.edits = stats.edits;
      child.injects = stats.injects;
      child.writes = stats.writes;
    }
    node = child;
  });
}

function rollup(node: SpaceNode): void {
  if (node.kind === "file" && node.children.length === 0) return;
  for (const child of node.children) rollup(child);
  node.weight = node.children.reduce((sum, child) => sum + child.weight, 0);
  node.bursts = node.children.reduce((sum, child) => sum + child.bursts, 0);
  node.sessions = Math.max(0, ...node.children.map((child) => child.sessions));
  node.reads = node.children.reduce((sum, child) => sum + child.reads, 0);
  node.edits = node.children.reduce((sum, child) => sum + child.edits, 0);
  node.injects = node.children.reduce((sum, child) => sum + child.injects, 0);
  node.writes = node.children.reduce((sum, child) => sum + child.writes, 0);
  node.children.sort((a, b) => b.weight - a.weight || a.name.localeCompare(b.name));
}

export function flattenFiles(node: SpaceNode): SpaceNode[] {
  if (node.kind === "file" && node.children.length === 0) return [node];
  return node.children.flatMap(flattenFiles);
}

export function boxColor(box: CityBox, hover: boolean): { top: string; left: string; right: string } {
  const total = box.reads + box.edits + box.injects + box.writes || 1;
  const inject = box.injects / total;
  const edit = (box.edits + box.writes) / total;
  let hue = 198;
  let sat = 58;
  let lit = box.kind === "dir" ? 28 : 48 + Math.min(22, box.weight * 4);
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
