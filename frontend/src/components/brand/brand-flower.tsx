"use client";

import { LatticeFlowerGarden } from "@/components/brand/lattice/lattice-flower";
import { cn } from "@/lib/utils";

/**
 * Full right-panel stage matching abhirupghosh.com paper canvas:
 * #f5f5f5 + grain + lattice dots + live hub flowers (v2-neuron engine).
 */
export function BrandPaperGarden({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "relative flex min-h-0 flex-1 flex-col items-center justify-center overflow-hidden",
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

      <div className="relative z-[1] flex w-full max-w-5xl flex-col items-center gap-8 px-4 py-10 sm:gap-10 sm:px-8">
        <LatticeFlowerGarden />
        <div className="max-w-md text-center">
          <p className="font-heading text-h4 tracking-tight text-[#2c2c2c]">
            Customer intelligence that gets work done
          </p>
          <p className="mt-2 text-body-sm leading-relaxed text-[#2c2c2c]/70">
            Engineering cycles, pipelines, and agent proof — one place for
            Neura.
          </p>
          <p className="mt-5 text-[11px] uppercase tracking-[0.16em] text-[#2c2c2c]/40">
            drag a flower head · hover for ripples
          </p>
        </div>
      </div>
    </div>
  );
}

/** Mobile compact garden (same live engine, shorter seats). */
export function BrandPaperGardenMobile({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "border-t border-border-default bg-[#f5f5f5] px-3 py-6",
        className,
      )}
    >
      <LatticeFlowerGarden className="max-w-none" />
      <p className="mt-3 text-center text-[11px] uppercase tracking-[0.14em] text-[#2c2c2c]/45">
        drag a flower head
      </p>
    </div>
  );
}
