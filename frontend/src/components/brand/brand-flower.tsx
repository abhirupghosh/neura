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
        drag a flower head · hover for ripples
      </p>
    </div>
  );
}

/**
 * Full right-panel stage matching abhirupghosh.com paper canvas.
 * Copy at the top; live flowers fill the remaining viewport.
 */
export function BrandPaperGarden({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        // h-full + flex-1: parent must be a flex column with min-h-0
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

      {/* Copy sits above the playfield so stems can reach the bottom */}
      <div className="relative z-[2] flex shrink-0 justify-center px-6 pb-2 pt-8 sm:px-10 sm:pt-10">
        <GardenCopy />
      </div>

      {/* Flowers fill the rest of the right viewport — needs non-zero flex height */}
      <div className="relative z-[1] min-h-0 w-full flex-1 basis-0">
        <LatticeFlowerGarden />
      </div>
    </div>
  );
}

/** Mobile: same paper garden — copy top, tall overlapping flowers below. */
export function BrandPaperGardenMobile({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "flex min-h-[70dvh] w-full flex-col border-t border-border-default bg-[#f5f5f5]",
        className,
      )}
    >
      <div className="relative z-[2] flex shrink-0 justify-center px-4 pb-2 pt-6">
        <GardenCopy />
      </div>
      {/* Explicit min-height so absolute seats are never 0×0 on mobile */}
      <div className="relative z-[1] min-h-[52dvh] w-full flex-1 basis-0">
        <LatticeFlowerGarden />
      </div>
    </div>
  );
}
