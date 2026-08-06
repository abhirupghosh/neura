"use client";

import { cn } from "@/lib/utils";

const FLOWERS_SRC = "/brand/flowers-frame.svg";

/**
 * Decorative Neura lattice flowers from the marketing site root
 * (Moodboard frame → `tools/flowers/frame.svg` on neura-website).
 *
 * Four flowers (red / pink / blue / yellow) on paper. Used on login and
 * light empty states — not dashboard chrome.
 *
 * Crops use CSS object-position on a plain <img> (not SVG <image href>) so
 * the asset always loads as a normal static file.
 */
export function BrandFlower({
  className,
  size = "lg",
  /** Which crop of the four-flower strip to show */
  variant = "all",
  /** Optional motion class applied to the graphic (defaults to brand-flower-sway) */
  motionClass = "brand-flower-sway",
}: {
  className?: string;
  /** sm: compact; md: form accent; lg: full brand panel strip; hero: one big flower */
  size?: "sm" | "md" | "lg" | "hero";
  variant?: "all" | "red" | "pink" | "blue" | "yellow";
  motionClass?: string | false;
}) {
  // Strip is 371×131 (~4 flowers). object-position picks one column.
  const objectPosition: Record<Exclude<typeof variant, "all">, string> = {
    red: "0% 50%",
    pink: "33% 50%",
    blue: "66% 50%",
    yellow: "100% 50%",
  };

  const sizeClass =
    size === "hero"
      ? "w-[min(48vw,220px)]"
      : size === "lg"
        ? "w-full max-w-[720px]"
        : size === "md"
          ? "w-[120px]"
          : "w-[200px]";

  // Single-flower crops: tall-ish frame so one bloom fills the box.
  // Full strip: natural wide aspect from the SVG itself.
  const frameClass =
    variant === "all"
      ? "aspect-[371/131] w-full"
      : size === "hero"
        ? "aspect-[3/4] w-full"
        : "aspect-square w-full";

  const graphicClass = cn(
    "relative z-[1] h-full w-full drop-shadow-sm",
    variant === "all" ? "object-contain" : "object-cover",
    motionClass || undefined,
  );

  return (
    <div
      className={cn("relative select-none", sizeClass, className)}
      aria-hidden
    >
      {/* Soft grain texture (website brand) */}
      <div
        className="pointer-events-none absolute inset-[-10%] opacity-[0.2] mix-blend-multiply"
        style={{
          backgroundImage: "url(/brand/grain.png)",
          backgroundSize: "180px 180px",
        }}
      />
      <div className={cn("relative z-[1]", frameClass)}>
        {/* eslint-disable-next-line @next/next/no-img-element -- static brand SVG from public/ */}
        <img
          src={FLOWERS_SRC}
          alt=""
          draggable={false}
          className={graphicClass}
          style={
            variant === "all"
              ? undefined
              : { objectPosition: objectPosition[variant] }
          }
        />
      </div>
    </div>
  );
}

/** Stacked hero: one big flower + the full strip underneath. */
export function BrandFlowerStage({ className }: { className?: string }) {
  return (
    <div
      className={cn(
        "relative flex w-full max-w-[720px] flex-col items-center gap-6",
        className,
      )}
      aria-hidden
    >
      {/* Floating accent blooms with staggered sway */}
      <div className="pointer-events-none absolute -left-2 top-[18%] hidden opacity-90 sm:block lg:-left-6">
        <BrandFlower
          size="sm"
          variant="red"
          className="w-[88px]"
          motionClass="brand-flower-sway-slow"
        />
      </div>
      <div className="pointer-events-none absolute -right-1 top-[8%] hidden opacity-90 sm:block lg:-right-4">
        <BrandFlower
          size="sm"
          variant="yellow"
          className="w-[76px]"
          motionClass="brand-flower-sway-delayed"
        />
      </div>

      <BrandFlower size="hero" variant="pink" />
      <BrandFlower size="lg" variant="all" className="opacity-95" />
    </div>
  );
}

/** Paper-band backdrop matching website v2 canvas (#f5f5f5). */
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
      {/* faint lattice dots */}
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
