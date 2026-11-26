"use client";

/**
 * Twin-city reconstruction: codebase on the left, harness memory on the
 * right. Tower height is burst-weighted attention — a flurry of edits
 * counts as one; later bursts in the same session stack.
 */

import { useEffect, useMemo, useRef, useState } from "react";

import {
  useTelemetryRepoSpace,
  useTelemetrySessionFiles,
  useTelemetrySessionSpace,
  type TelemetrySpace,
} from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import {
  boxColor,
  computeFit,
  emptyForest,
  flattenFiles,
  forestFromHotspots,
  layoutForest,
  worldProject,
  type CityBox,
} from "./space-layout";

export function CodeSpace3D({
  sessionId,
  repoKey,
  fill = false,
}: {
  sessionId?: string;
  repoKey?: string;
  fill?: boolean;
}) {
  const session = useTelemetrySessionSpace(sessionId);
  const repo = useTelemetryRepoSpace(repoKey);
  const hotspots = useTelemetrySessionFiles(sessionId);
  const spaceData = sessionId ? session.data : repo.data;
  const error = sessionId ? session.error : repo.error;
  const loading = sessionId ? session.isLoading : repo.isLoading;

  const forest = useMemo<TelemetrySpace>(() => {
    if (spaceData && (spaceData.files > 0 || spaceData.memory_files > 0)) {
      return spaceData;
    }
    const rows = hotspots.data?.files ?? [];
    if (rows.length > 0) return forestFromHotspots(rows);
    return spaceData ?? emptyForest();
  }, [hotspots.data?.files, spaceData]);

  if (error && forest.files === 0 && forest.memory_files === 0) {
    return (
      <div
        className={cn(
          "rounded-lg border p-4 text-sm text-destructive",
          fill && "h-full",
        )}
        data-testid="code-space-error"
      >
        {error.message || "Failed to load space reconstruction."}
      </div>
    );
  }
  if (loading && !spaceData && !hotspots.data) {
    return (
      <div
        className={cn(
          "rounded-lg border p-6 text-sm text-muted-foreground",
          fill && "h-full",
        )}
        data-testid="code-space-loading"
      >
        Reconstructing the agent’s path…
      </div>
    );
  }
  return <SpaceCanvas forest={forest} fill={fill} />;
}

function SpaceCanvas({ forest, fill }: { forest: TelemetrySpace; fill?: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const boxes = useMemo(() => layoutForest(forest), [forest]);
  const [yaw, setYaw] = useState(-0.62);
  const [pitch, setPitch] = useState(0.52);
  const [zoom, setZoom] = useState(1);
  const [hover, setHover] = useState<CityBox | null>(null);
  const view = useRef({ scale: 42, cx: 0, cy: 0 });
  const drag = useRef<{ x: number; y: number; yaw: number; pitch: number; moved: boolean } | null>(
    null,
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    const frame = frameRef.current;
    if (!canvas || !frame) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const draw = (cssWidth: number, cssHeight: number) => {
      const fitted = paintCity(ctx, boxes, yaw, pitch, zoom, hover, cssWidth, cssHeight);
      view.current = fitted;
    };
    const resize = () => {
      const rect = frame.getBoundingClientRect();
      const cssWidth = Math.max(1, rect.width);
      const cssHeight = Math.max(1, rect.height);
      if (cssWidth < 8 || cssHeight < 8) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.max(1, Math.floor(cssWidth * dpr));
      canvas.height = Math.max(1, Math.floor(cssHeight * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      draw(cssWidth, cssHeight);
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(frame);
    return () => {
      ro.disconnect();
    };
  }, [boxes, yaw, pitch, zoom, hover]);

  function hit(clientX: number, clientY: number): CityBox | null {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const px = clientX - rect.left;
    const py = clientY - rect.top;
    const { scale, cx, cy } = view.current;
    let best: { box: CityBox; z: number } | null = null;
    for (const box of boxes) {
      if (box.kind !== "file") continue;
      const top = project(box.x + box.w / 2, box.y + box.h, box.z + box.d / 2, yaw, pitch, scale, cx, cy);
      const dx = px - top[0];
      const dy = py - top[1];
      if (dx * dx + dy * dy < 14 * 14 && (!best || top[2] > best.z)) {
        best = { box, z: top[2] };
      }
    }
    return best?.box ?? null;
  }

  return (
    <div
      className={cn(
        "overflow-hidden rounded-lg border bg-card text-card-foreground",
        fill ? "flex h-full min-h-0 flex-col" : "shrink-0",
      )}
      data-testid="code-space-3d"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2">
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            Twin reconstruction
          </div>
          <p className="text-[11px] text-muted-foreground">
            Left is the codebase the agent walked. Right is harness memory.
            Height is unique bursts — a rapid edit flurry is one; later visits
            in the session stack.
          </p>
        </div>
        <div className="flex gap-3 font-mono text-[10px] text-muted-foreground">
          <span>{forest.files} files</span>
          <span>{forest.memory_files} memory</span>
          <span>gap {forest.burst_gap_seconds}s</span>
        </div>
      </div>
      {forest.files === 0 && forest.memory_files === 0 && (
        <div
          className="border-b border-border px-3 py-2 text-[12px] text-muted-foreground"
          data-testid="code-space-empty"
        >
          No file or memory path in this view yet. Open a session that edited
          code — towers appear from telemetry file touches (a burst of edits
          counts as one).
        </div>
      )}
      {forest.files > 0 && (
        <ul
          className="flex flex-wrap gap-1.5 border-b border-border px-3 py-2 font-mono text-[10px] text-muted-foreground"
          data-testid="code-space-file-list"
        >
          {flattenFiles(forest.code)
            .slice(0, 16)
            .map((file) => (
              <li
                key={file.path}
                className="rounded-md bg-surface-info px-1.5 py-0.5 text-surface-info-foreground"
                title={file.path}
              >
                {file.path.split("/").slice(-2).join("/")}
              </li>
            ))}
        </ul>
      )}
      <div
        ref={frameRef}
        className={cn(
          "relative w-full",
          fill ? "min-h-0 flex-1" : "h-[420px] shrink-0",
        )}
      >
        <canvas
          ref={canvasRef}
          className="absolute inset-0 block h-full w-full cursor-grab active:cursor-grabbing"
          onPointerDown={(event) => {
            drag.current = { x: event.clientX, y: event.clientY, yaw, pitch, moved: false };
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={(event) => {
            if (drag.current) {
              const dx = event.clientX - drag.current.x;
              const dy = event.clientY - drag.current.y;
              if (Math.abs(dx) + Math.abs(dy) > 3) drag.current.moved = true;
              setYaw(drag.current.yaw + dx * 0.008);
              setPitch(Math.max(0.18, Math.min(1.1, drag.current.pitch + dy * 0.006)));
            } else {
              setHover(hit(event.clientX, event.clientY));
            }
          }}
          onPointerUp={() => {
            drag.current = null;
          }}
          onWheel={(event) => {
            event.preventDefault();
            setZoom((value) => Math.max(0.45, Math.min(2.8, value * (event.deltaY > 0 ? 0.94 : 1.06))));
          }}
        />
        <div className="pointer-events-none absolute left-3 top-3 space-y-1 text-[10px] font-medium tracking-wide">
          <div className="rounded-full bg-surface-info px-2 py-0.5 text-surface-info-foreground">code</div>
          <div className="rounded-full bg-surface-warning px-2 py-0.5 text-surface-warning-foreground">memory</div>
        </div>
        {hover && (
          <div
            className={cn(
              "pointer-events-none absolute bottom-3 left-3 right-3 rounded-md border border-border bg-popover px-3 py-2 font-mono text-[11px] text-popover-foreground shadow-md backdrop-blur",
            )}
            data-testid="code-space-hover"
          >
            <div className="truncate text-popover-foreground">{hover.path || hover.name}</div>
            <div className="text-muted-foreground">
              {hover.island} · {hover.bursts} burst{hover.bursts === 1 ? "" : "s"} ·{" "}
              {hover.sessions} session{hover.sessions === 1 ? "" : "s"} · weight{" "}
              {hover.weight.toFixed(2)}
              {hover.edits ? ` · ${hover.edits} edits` : ""}
              {hover.reads ? ` · ${hover.reads} reads` : ""}
              {hover.injects ? ` · ${hover.injects} inject` : ""}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function project(
  x: number,
  y: number,
  z: number,
  yaw: number,
  pitch: number,
  scale: number,
  cx: number,
  cy: number,
): [number, number, number] {
  const [wx, wy, zp] = worldProject(x, y, z, yaw, pitch);
  return [cx + wx * scale, cy - wy * scale, zp];
}

function paintCity(
  ctx: CanvasRenderingContext2D,
  boxes: CityBox[],
  yaw: number,
  pitch: number,
  zoom: number,
  hover: CityBox | null,
  width: number,
  height: number,
): { scale: number; cx: number; cy: number } {
  ctx.clearRect(0, 0, width, height);
  const grod = ctx.createLinearGradient(0, 0, 0, height);
  grod.addColorStop(0, "#10161c");
  grod.addColorStop(1, "#07090c");
  ctx.fillStyle = grod;
  ctx.fillRect(0, 0, width, height);

  const fitted = computeFit(boxes, yaw, pitch, width, height, zoom);
  const { scale, cx, cy } = fitted;
  const sorted = [...boxes].sort((a, b) => {
    const az = project(a.x + a.w / 2, a.y, a.z + a.d / 2, yaw, pitch, scale, cx, cy)[2];
    const bz = project(b.x + b.w / 2, b.y, b.z + b.d / 2, yaw, pitch, scale, cx, cy)[2];
    return az - bz;
  });

  drawGround(ctx, boxes, yaw, pitch, scale, cx, cy);

  for (const box of sorted) {
    const colors = boxColor(box, hover?.path === box.path && hover?.island === box.island);
    drawBox(ctx, box, yaw, pitch, scale, cx, cy, colors);
  }

  const labels = sorted
    .filter((box) => box.kind === "file")
    .sort((a, b) => b.h - a.h)
    .slice(0, 8);
  ctx.font = "11px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  for (const box of labels) {
    const [sx, sy] = project(
      box.x + box.w / 2,
      box.y + box.h,
      box.z + box.d / 2,
      yaw,
      pitch,
      scale,
      cx,
      cy,
    );
    ctx.fillStyle = "rgba(0,0,0,0.55)";
    const name = box.name.length > 22 ? `${box.name.slice(0, 20)}…` : box.name;
    const tw = ctx.measureText(name).width;
    ctx.fillRect(sx - tw / 2 - 4, sy - 14, tw + 8, 16);
    ctx.fillStyle = box.island === "memory" ? "#fde68a" : "#a5f3fc";
    ctx.fillText(name, sx, sy - 2);
  }
  return fitted;
}

function drawGround(
  ctx: CanvasRenderingContext2D,
  boxes: CityBox[],
  yaw: number,
  pitch: number,
  scale: number,
  cx: number,
  cy: number,
) {
  let x0 = -6;
  let x1 = 6;
  let z0 = -6;
  let z1 = 6;
  if (boxes.length > 0) {
    x0 = Math.min(...boxes.map((box) => box.x)) - 0.6;
    x1 = Math.max(...boxes.map((box) => box.x + box.w)) + 0.6;
    z0 = Math.min(...boxes.map((box) => box.z)) - 0.6;
    z1 = Math.max(...boxes.map((box) => box.z + box.d)) + 0.6;
  }
  const pad = (x: number, y: number, z: number) =>
    project(x, y, z, yaw, pitch, scale, cx, cy);
  const a = pad(x0, 0, z0);
  const b = pad(x1, 0, z0);
  const c = pad(x1, 0, z1);
  const d = pad(x0, 0, z1);
  ctx.beginPath();
  ctx.moveTo(a[0], a[1]);
  ctx.lineTo(b[0], b[1]);
  ctx.lineTo(c[0], c[1]);
  ctx.lineTo(d[0], d[1]);
  ctx.closePath();
  ctx.fillStyle = "rgba(255,255,255,0.04)";
  ctx.fill();
  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.stroke();
}

function drawBox(
  ctx: CanvasRenderingContext2D,
  box: CityBox,
  yaw: number,
  pitch: number,
  scale: number,
  cx: number,
  cy: number,
  colors: { top: string; left: string; right: string },
) {
  const x0 = box.x;
  const x1 = box.x + box.w;
  const z0 = box.z;
  const z1 = box.z + box.d;
  const y0 = box.y;
  const y1 = box.y + box.h;
  const p = (x: number, y: number, z: number) => project(x, y, z, yaw, pitch, scale, cx, cy);
  const face = (pts: [number, number, number][], fill: string) => {
    const screen = pts.map(([x, y, z]) => p(x, y, z));
    ctx.beginPath();
    ctx.moveTo(screen[0][0], screen[0][1]);
    for (let i = 1; i < screen.length; i++) ctx.lineTo(screen[i][0], screen[i][1]);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = "rgba(0,0,0,0.28)";
    ctx.stroke();
  };
  face(
    [
      [x0, y1, z0],
      [x1, y1, z0],
      [x1, y1, z1],
      [x0, y1, z1],
    ],
    colors.top,
  );
  face(
    [
      [x0, y0, z1],
      [x1, y0, z1],
      [x1, y1, z1],
      [x0, y1, z1],
    ],
    colors.left,
  );
  face(
    [
      [x1, y0, z0],
      [x1, y0, z1],
      [x1, y1, z1],
      [x1, y1, z0],
    ],
    colors.right,
  );
}
