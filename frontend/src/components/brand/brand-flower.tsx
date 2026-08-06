"use client";

import { useCallback, useState } from "react";

import { cn } from "@/lib/utils";

export type FlowerColor = "red" | "pink" | "blue" | "yellow";

const FLOWER_SRC: Record<FlowerColor, string> = {
  red: "/brand/flowers/red.svg",
  pink: "/brand/flowers/pink.svg",
  blue: "/brand/flowers/blue.svg",
  yellow: "/brand/flowers/yellow.svg",
};

const FLOWER_LABEL: Record<FlowerColor, string> = {
  red: "Red lattice flower",
  pink: "Pink lattice flower",
  blue: "Blue lattice flower",
  yellow: "Yellow lattice flower",
};

const FLOWERS: FlowerColor[] = ["red", "pink", "blue", "yellow"];

/**
 * Single lattice flower (from neura-website moodboard frame).
 * Interactive: hover lift + click bounce.
 */
export function InteractiveFlower({
  color,
  className,
  size = "md",
}: {
  color: FlowerColor;
  className?: string;
  size?: "sm" | "md" | "lg";
}) {
  const [bouncing, setBouncing] = useState(false);

  const onActivate = useCallback(() => {
    setBouncing(true);
  }, []);

  const sizeClass =
    size === "lg"
      ? "w-[min(16vw,132px)] sm:w-[min(14vw,148px)]"
      : size === "sm"
        ? "w-[72px]"
        : "w-[min(20vw,112px)]";

  const idleSway =
    color === "blue"
      ? "brand-flower-sway-slow"
      : color === "pink" || color === "yellow"
        ? "brand-flower-sway-delayed"
        : "brand-flower-sway";

  return (
    <button
      type="button"
      aria-label={FLOWER_LABEL[color]}
      onClick={onActivate}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onActivate();
        }
      }}
      className={cn(
        "group relative inline-flex cursor-pointer appearance-none border-0 bg-transparent p-1",
        "outline-none transition-transform duration-300 ease-out",
        "hover:-translate-y-2 hover:scale-105",
        "focus-visible:ring-2 focus-visible:ring-[#2c2c2c]/35 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f5f5f5]",
        "active:scale-95",
        sizeClass,
        className,
      )}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- static brand SVG */}
      <img
        src={FLOWER_SRC[color]}
        alt=""
        draggable={false}
        onAnimationEnd={() => {
          if (bouncing) setBouncing(false);
        }}
        className={cn(
          "h-auto w-full select-none drop-shadow-sm",
          bouncing ? "brand-flower-bounce" : idleSway,
        )}
        style={
          bouncing
            ? undefined
            : {
                animationDelay:
                  color === "red"
                    ? "0s"
                    : color === "pink"
                      ? "0.4s"
                      : color === "blue"
                        ? "0.8s"
                        : "1.2s",
              }
        }
      />
    </button>
  );
}

/**
 * Four interactive flowers on website paper + lattice (abhirupghosh.com home canvas).
 */
export function FlowerGarden({
  className,
  size = "md",
}: {
  className?: string;
  size?: "sm" | "md" | "lg";
}) {
  return (
    <div
      className={cn(
        "relative flex flex-wrap items-end justify-center gap-3 sm:gap-5 md:gap-8",
        className,
      )}
    >
      {FLOWERS.map((color) => (
        <InteractiveFlower key={color} color={color} size={size} />
      ))}
    </div>
  );
}

/**
 * Full right-panel stage matching abhirupghosh.com paper canvas:
 * #f5f5f5 + grain + lattice dots + interactive flowers + tagline.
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
      {/* Lattice dots — same spirit as website page grid */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.4]"
        style={{
          backgroundImage:
            "radial-gradient(circle, rgba(44,44,44,0.14) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      />

      <div className="relative z-[1] flex w-full max-w-4xl flex-col items-center gap-12 px-6 py-12 sm:px-10">
        <FlowerGarden size="lg" className="min-h-[180px] items-end gap-4 sm:gap-6 md:gap-10" />
        <div className="max-w-md text-center">
          <p className="font-heading text-h4 tracking-tight text-[#2c2c2c]">
            Customer intelligence that gets work done
          </p>
          <p className="mt-2 text-body-sm leading-relaxed text-[#2c2c2c]/70">
            Engineering cycles, pipelines, and agent proof — one place for
            Neura.
          </p>
          <p className="mt-5 text-[11px] uppercase tracking-[0.16em] text-[#2c2c2c]/40">
            tap a flower
          </p>
        </div>
      </div>
    </div>
  );
}

/** @deprecated Prefer FlowerGarden / BrandPaperGarden */
export function BrandFlower({
  className,
  size = "lg",
  variant = "all",
}: {
  className?: string;
  size?: "sm" | "md" | "lg" | "hero";
  variant?: "all" | FlowerColor;
  motionClass?: string | false;
}) {
  if (variant === "all") {
    return (
      <div className={cn("w-full max-w-[560px]", className)} aria-hidden>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src="/brand/flowers-frame.svg"
          alt=""
          className="brand-flower-sway h-auto w-full"
          draggable={false}
        />
      </div>
    );
  }
  return (
    <InteractiveFlower
      color={variant}
      size={size === "hero" || size === "lg" ? "lg" : size === "sm" ? "sm" : "md"}
      className={className}
    />
  );
}

/** @deprecated Prefer BrandPaperGarden */
export function BrandFlowerStage({ className }: { className?: string }) {
  return (
    <div className={cn("w-full", className)}>
      <FlowerGarden size="lg" />
    </div>
  );
}

/** @deprecated Prefer BrandPaperGarden */
export function BrandPaperPanel({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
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
        className="pointer-events-none absolute inset-0 opacity-[0.35]"
        style={{
          backgroundImage:
            "radial-gradient(circle, rgba(44,44,44,0.12) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      />
      <div className="relative z-[1] flex w-full flex-col items-center gap-8 px-6 py-12 sm:px-10">
        {children}
      </div>
    </div>
  );
}
