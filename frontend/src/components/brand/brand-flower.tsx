"use client";

import type { CSSProperties } from "react";

import { LatticeFlowerGarden } from "@/components/brand/lattice/lattice-flower";
import { cn } from "@/lib/utils";

/**
 * Paper canvas (right panel) — texture only; no copy.
 * Live flowers live in {@link LoginFlowerStage} so they can free-roam the viewport.
 */
export function BrandPaperGarden({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "relative flex h-full min-h-0 w-full flex-1 flex-col overflow-hidden",
        "bg-bg-canvas",
        className,
      )}
      aria-hidden
    >
      <div
        className="pointer-events-none absolute inset-0 opacity-14 [background-image:var(--grain)] [background-size:var(--grain-size)]"
        style={
          {
            "--grain": "url(/brand/grain.png)",
            "--grain-size": "220px 220px",
          } as CSSProperties
        }
      />
      <div className="pointer-events-none absolute inset-0 bg-paper-dots opacity-40" />

      {/* Empty flex space — flowers paint in the free-roam stage above */}
      <div className="relative z-[1] min-h-0 w-full flex-1 basis-0" />
    </div>
  );
}

/** Mobile paper strip under the form (texture only; flowers free-roam). */
export function BrandPaperGardenMobile({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "flex min-h-[42dvh] w-full flex-col border-t border-border-default bg-bg-canvas",
        className,
      )}
      aria-hidden
    >
      <div className="relative z-[1] min-h-[28dvh] w-full flex-1 basis-0" />
    </div>
  );
}

/**
 * Full-viewport free-roam stage. Canvas covers the whole screen; only head
 * handles capture pointer events so the form stays clickable underneath.
 */
export function LoginFlowerStage({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "login-flower-stage pointer-events-none fixed inset-0 z-40 overflow-visible max-sm:hidden",
        className,
      )}
      aria-hidden={false}
    >
      <LatticeFlowerGarden freeRoam className="h-full w-full" />
    </div>
  );
}
