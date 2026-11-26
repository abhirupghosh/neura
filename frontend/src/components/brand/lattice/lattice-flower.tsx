"use client";

import { useEffect, useRef, type CSSProperties } from "react";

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
  red: "Red lattice flower — drag anywhere",
  pink: "Pink lattice flower — drag anywhere",
  blue: "Blue lattice flower — drag anywhere",
  yellow: "Yellow lattice flower — drag anywhere",
};

/**
 * One live lattice flower. When freeRoam is true, seats cover the full stage
 * so heads can be dragged over the login form and white space.
 */
export function LatticeFlower({
  figure,
  className,
  columnIndex = 0,
  columnCount = 4,
  freeRoam = false,
}: {
  figure: FlowerFigureName;
  className?: string;
  columnIndex?: number;
  columnCount?: number;
  freeRoam?: boolean;
}) {
  const seatRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = seatRef.current;
    if (!el) return;
    const destroy = mountLatticeFlower(el, figure, {
      columnIndex,
      columnCount,
      freeRoam,
    });
    return destroy;
  }, [figure, columnIndex, columnCount, freeRoam]);

  return (
    <div
      ref={seatRef}
      className={cn("lattice-flower-seat relative [z-index:var(--z)]", className)}
      role="img"
      aria-label={FLOWER_LABEL[figure]}
      data-column={columnIndex}
      style={{ "--z": columnIndex + 1 } as CSSProperties}
    />
  );
}

/**
 * All four hub flowers. With freeRoam, each seat is full-bleed over the stage
 * so blooms can cross the form and each other.
 */
export function LatticeFlowerGarden({
  className,
  freeRoam = false,
}: {
  className?: string;
  freeRoam?: boolean;
}) {
  return (
    <div
      className={cn(
        "lattice-flower-garden relative h-full min-h-[200px] w-full",
        freeRoam && "lattice-flower-garden--free-roam",
        className,
      )}
    >
      {HUB_FLOWERS.map((figure, i) => (
        <LatticeFlower
          key={figure}
          figure={figure}
          columnIndex={i}
          columnCount={HUB_FLOWERS.length}
          freeRoam={freeRoam}
          className="absolute inset-0"
        />
      ))}
    </div>
  );
}
