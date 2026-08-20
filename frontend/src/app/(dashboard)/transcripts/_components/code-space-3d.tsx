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
  emptyForest,
  flattenFiles,
  forestFromHotspots,
  layoutForest,
  type CityBox,
} from "./space-layout";

export function CodeSpace3D({
  sessionId,
  repoKey,
}: {
  sessionId?: string;
  repoKey?: string;
}) {
  const session = useTelemetrySessionSpace(sessionId);
  const repo = useTelemetryRepoSpace(repoKey);
  const hotspots = useTelemetrySessionFiles(sessionId);
  const spaceData = sessionId ? session.data : repo.data;
  const error = sessionId ? session.error : repo.error;
  const loading = sessionId ? session.isLoading : repo.isLoading;

  const forest: TelemetrySpace = (() => {
    if (spaceData && (spaceData.files > 0 || spaceData.memory_files > 0)) {
      return spaceData;
    }
    const rows = hotspots.data?.files ?? [];
    if (rows.length > 0) return forestFromHotspots(rows);
    return spaceData ?? emptyForest();
  })();

  if (error && forest.files === 0 && forest.memory_files === 0) {
    return (
      <div className="rounded-lg border p-4 text-sm text-destructive" data-testid="code-space-error">
        {error.message || "Failed to load space reconstruction."}
      </div>
    );
  }
  if (loading && !spaceData && !hotspots.data) {
    return (
      <div className="rounded-lg border p-6 text-sm text-muted-foreground" data-testid="code-space-loading">
        Reconstructing the agent’s path…
      </div>
    );
  }
  return <SpaceCanvas forest={forest} />;
}

function SpaceCanvas({ forest }: { forest: TelemetrySpace }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxes = useMemo(() => layoutForest(forest), [forest]);
  const [yaw, setYaw] = useState(-0.62);
  const [pitch, setPitch] = useState(0.52);
  const [scale, setScale] = useState(42);
  const [hover, setHover] = useState<CityBox | null>(null);
  const drag = useRef<{ x: number; y: number; yaw: number; pitch: number; moved: boolean } | null>(
    null,
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const draw = () => {
      paintCity(ctx, canvas, boxes, yaw, pitch, scale, hover);
    };
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.max(1, Math.floor(rect.width * dpr));
      canvas.height = Math.max(1, Math.floor(rect.height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      draw();
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    const frame = requestAnimationFrame(draw);
    return () => {
      ro.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [boxes, yaw, pitch, scale, hover]);

  function hit(clientX: number, clientY: number): CityBox | null {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const px = clientX - rect.left;
    const py = clientY - rect.top;
    const cx = rect.width / 2;
    const cy = rect.height * 0.62;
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
    <div className="overflow-hidden rounded-lg border bg-[#0c1014]" data-testid="code-space-3d">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 px-3 py-2">
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wide text-white/50">
            Twin reconstruction
          </div>
          <p className="text-[11px] text-white/60">
            Left is the codebase the agent walked. Right is harness memory.
            Height is unique bursts — a rapid edit flurry is one; later visits
            in the session stack.
          </p>
        </div>
        <div className="flex gap-3 font-mono text-[10px] text-white/55">
          <span>{forest.files} files</span>
          <span>{forest.memory_files} memory</span>
          <span>gap {forest.burst_gap_seconds}s</span>
        </div>
      </div>
      {forest.files === 0 && forest.memory_files === 0 && (
        <div
          className="border-b border-white/10 px-3 py-2 text-[12px] text-white/70"
          data-testid="code-space-empty"
        >
          No file or memory path in this view yet. Open a session that edited
          code — towers appear from telemetry file touches (a burst of edits
          counts as one).
        </div>
      )}
      {forest.files > 0 && (
        <ul
          className="flex flex-wrap gap-1.5 border-b border-white/10 px-3 py-2 font-mono text-[10px] text-white/70"
          data-testid="code-space-file-list"
        >
          {flattenFiles(forest.code)
            .slice(0, 16)
            .map((file) => (
              <li
                key={file.path}
                className="rounded-md bg-white/5 px-1.5 py-0.5 text-cyan-100"
                title={file.path}
              >
                {file.path.split("/").slice(-2).join("/")}
              </li>
            ))}
        </ul>
      )}
      <div className="relative">
        <canvas
          ref={canvasRef}
          className="h-[420px] w-full cursor-grab active:cursor-grabbing"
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
            setScale((value) => Math.max(22, Math.min(90, value * (event.deltaY > 0 ? 0.94 : 1.06))));
          }}
        />
        <div className="pointer-events-none absolute left-3 top-3 space-y-1 text-[10px] font-medium tracking-wide text-white/70">
          <div className="rounded-full bg-cyan-400/20 px-2 py-0.5 text-cyan-100">code</div>
          <div className="rounded-full bg-amber-400/20 px-2 py-0.5 text-amber-100">memory</div>
        </div>
        {hover && (
          <div
            className={cn(
              "pointer-events-none absolute bottom-3 left-3 right-3 rounded-md border border-white/10 bg-black/70 px-3 py-2 font-mono text-[11px] text-white/90 backdrop-blur",
            )}
            data-testid="code-space-hover"
          >
            <div className="truncate text-white">{hover.path || hover.name}</div>
            <div className="text-white/55">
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
  const cos = Math.cos(yaw);
  const sin = Math.sin(yaw);
  const xr = x * cos - z * sin;
  const zr = x * sin + z * cos;
  const cp = Math.cos(pitch);
  const sp = Math.sin(pitch);
  const yp = y * cp - zr * sp;
  const zp = y * sp + zr * cp;
  const persp = 520 / (520 + zp * 18);
  return [cx + xr * scale * persp, cy - yp * scale * persp, zp];
}

function paintCity(
  ctx: CanvasRenderingContext2D,
  canvas: HTMLCanvasElement,
  boxes: CityBox[],
  yaw: number,
  pitch: number,
  scale: number,
  hover: CityBox | null,
) {
  const width = canvas.clientWidth || canvas.width;
  const height = canvas.clientHeight || canvas.height;
  ctx.clearRect(0, 0, width, height);
  const grod = ctx.createLinearGradient(0, 0, 0, height);
  grod.addColorStop(0, "#10161c");
  grod.addColorStop(1, "#07090c");
  ctx.fillStyle = grod;
  ctx.fillRect(0, 0, width, height);

  const cx = width / 2;
  const cy = height * 0.62;
  const sorted = [...boxes].sort((a, b) => {
    const az = project(a.x + a.w / 2, a.y, a.z + a.d / 2, yaw, pitch, scale, cx, cy)[2];
    const bz = project(b.x + b.w / 2, b.y, b.z + b.d / 2, yaw, pitch, scale, cx, cy)[2];
    return az - bz;
  });

  drawGround(ctx, yaw, pitch, scale, cx, cy);

  for (const box of sorted) {
    const colors = boxColor(box, hover?.path === box.path && hover?.island === box.island);
    drawBox(ctx, box, yaw, pitch, scale, cx, cy, colors);
  }
}

function drawGround(
  ctx: CanvasRenderingContext2D,
  yaw: number,
  pitch: number,
  scale: number,
  cx: number,
  cy: number,
) {
  ctx.strokeStyle = "rgba(255,255,255,0.05)";
  ctx.lineWidth = 1;
  for (let i = -6; i <= 6; i++) {
    const a = project(-8, 0, i, yaw, pitch, scale, cx, cy);
    const b = project(8, 0, i, yaw, pitch, scale, cx, cy);
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
    const c = project(i, 0, -8, yaw, pitch, scale, cx, cy);
    const d = project(i, 0, 8, yaw, pitch, scale, cx, cy);
    ctx.beginPath();
    ctx.moveTo(c[0], c[1]);
    ctx.lineTo(d[0], d[1]);
    ctx.stroke();
  }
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
