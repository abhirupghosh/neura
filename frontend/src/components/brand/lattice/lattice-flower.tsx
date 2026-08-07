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
 * One live lattice flower: port of neura-website hub totem engine.
 * Seat is typically the full garden playfield; columnIndex places the stem.
 */
export function LatticeFlower({
  figure,
  className,
  columnIndex = 0,
  columnCount = 4,
}: {
  figure: FlowerFigureName;
  className?: string;
  columnIndex?: number;
  columnCount?: number;
}) {
  const seatRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = seatRef.current;
    if (!el) return;
    const destroy = mountLatticeFlower(el, figure, {
      columnIndex,
      columnCount,
    });
    return destroy;
  }, [figure, columnIndex, columnCount]);

  return (
    <div
      ref={seatRef}
      className={cn("lattice-flower-seat relative", className)}
      role="img"
      aria-label={FLOWER_LABEL[figure]}
      style={{ zIndex: columnIndex + 1 }}
    />
  );
}

/**
 * All four hub flowers sharing one full-size playfield so they can overlap
 * and drag across the whole right panel.
 */
export function LatticeFlowerGarden({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        // absolute seats need a sized containing block — h-full from flex parent
        "lattice-flower-garden relative h-full min-h-[200px] w-full",
        className,
      )}
    >
      {HUB_FLOWERS.map((figure, i) => (
        <LatticeFlower
          key={figure}
          figure={figure}
          columnIndex={i}
          columnCount={HUB_FLOWERS.length}
          // Full-bleed seat: every engine shares the garden bounds
          className="absolute inset-0"
        />
      ))}
    </div>
  );
}
