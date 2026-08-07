"use client";

import { useEffect, useRef } from "react";

import { cn } from "@/lib/utils";
import {
  mountLatticeFlower,
  type FlowerFigureName,
} from "@/components/brand/lattice/flower-engine";

/** Hub-page figures from neura-website (PAGE_FIGURE). */
export const HUB_FLOWERS: FlowerFigureName[] = [
  "red",
  "pink",
  "blue",
  "yellow",
];

const FLOWER_LABEL: Record<FlowerFigureName, string> = {
  red: "Red lattice flower — drag the head",
  pink: "Pink lattice flower — drag the head",
  blue: "Blue lattice flower — drag the head",
  yellow: "Yellow lattice flower — drag the head",
};

/**
 * One live lattice flower: port of neura-website hub totem engine
 * (v2-neuron.ts + figure data). Drag the head, hover for attraction/ripples,
 * release for action-potential pulse lighting.
 */
export function LatticeFlower({
  figure,
  className,
}: {
  figure: FlowerFigureName;
  className?: string;
}) {
  const seatRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = seatRef.current;
    if (!el) return;
    const destroy = mountLatticeFlower(el, figure);
    return destroy;
  }, [figure]);

  return (
    <div
      ref={seatRef}
      className={cn("lattice-flower-seat relative", className)}
      role="img"
      aria-label={FLOWER_LABEL[figure]}
    />
  );
}

/**
 * All four hub flowers from abhirupghosh.com (products/solutions/customers/pricing
 * figures: pink/red/blue/yellow — we show the full set as red·pink·blue·yellow).
 */
export function LatticeFlowerGarden({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "relative flex w-full max-w-5xl flex-wrap items-end justify-center gap-2 sm:gap-4 md:gap-6",
        className,
      )}
    >
      {HUB_FLOWERS.map((figure) => (
        <LatticeFlower
          key={figure}
          figure={figure}
          className="h-[min(52vh,420px)] w-[min(22vw,160px)] min-w-[100px] flex-1 basis-[100px] sm:min-w-[120px]"
        />
      ))}
    </div>
  );
}
