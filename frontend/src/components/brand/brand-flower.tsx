"use client";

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
        className="pointer-events-none absolute inset-0 opacity-[0.14]"
        style={{
          backgroundImage: "url(/brand/grain.png)",
          backgroundSize: "220px 220px",
        }}
      />
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.4]"
        style={{
          backgroundImage:
            "radial-gradient(circle, rgba(44,44,44,0.14) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      />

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
