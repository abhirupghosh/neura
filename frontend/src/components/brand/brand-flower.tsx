"use client";

import { LatticeFlowerGarden } from "@/components/brand/lattice/lattice-flower";
import { cn } from "@/lib/utils";

function GardenCopy({ className }: { className?: string }) {
  return (
    <div className={cn("max-w-lg text-center", className)}>
      <p className="font-heading text-h4 tracking-tight text-[#2c2c2c] sm:text-h3">
        Customer intelligence that gets work done
      </p>
      <p className="mt-2 text-body-sm leading-relaxed text-[#2c2c2c]/70">
        Engineering cycles, pipelines, and agent proof — one place for Neura.
      </p>
      <p className="mt-3 text-[11px] uppercase tracking-[0.16em] text-[#2c2c2c]/40">
        drag a flower anywhere · drop it on the form
      </p>
    </div>
  );
}

/**
 * Paper canvas (right panel) — copy only.
 * Live flowers live in {@link LoginFlowerStage} so they can free-roam the viewport.
 */
export function BrandPaperGarden({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "relative flex h-full min-h-0 w-full flex-1 flex-col overflow-hidden",
        "bg-[#f5f5f5] text-[#2c2c2c]",
        className,
      )}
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

      <div className="relative z-[2] flex shrink-0 justify-center px-6 pb-2 pt-8 sm:px-10 sm:pt-10">
        <GardenCopy />
      </div>

      {/* Empty flex space — flowers paint in the free-roam stage above */}
      <div className="relative z-[1] min-h-0 w-full flex-1 basis-0" />
    </div>
  );
}

/** Mobile paper strip under the form (copy only; flowers free-roam). */
export function BrandPaperGardenMobile({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "flex min-h-[42dvh] w-full flex-col border-t border-border-default bg-[#f5f5f5]",
        className,
      )}
    >
      <div className="relative z-[2] flex shrink-0 justify-center px-4 pb-2 pt-6">
        <GardenCopy />
      </div>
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
        "login-flower-stage pointer-events-none fixed inset-0 z-40 overflow-visible",
        className,
      )}
      aria-hidden={false}
    >
      <LatticeFlowerGarden freeRoam className="h-full w-full" />
    </div>
  );
}
