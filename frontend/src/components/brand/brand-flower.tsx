"use client";

import { cn } from "@/lib/utils";

/**
 * Decorative Neura lattice flowers from the marketing site root
 * (Moodboard frame → `tools/flowers/frame.svg` on neura-website).
 *
 * Four flowers (red / pink / blue / yellow) on paper. Used on login and
 * light empty states — not dashboard chrome.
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
  // Strip is 371×131. Flowers sit at x≈0 / 101 / 201 / 306 (≈93-wide each).
  const crop: Record<Exclude<typeof variant, "all">, string> = {
    red: "0 0 93 131",
    pink: "93 0 93 131",
    blue: "186 0 93 131",
    yellow: "278 0 93 131",
  };

  const sizeClass =
    size === "hero"
      ? "w-[min(72vw,340px)]"
      : size === "lg"
        ? "w-full max-w-[720px]"
        : size === "md"
          ? "w-[148px]"
          : "w-[200px]";

  const graphicClass = cn(
    "relative z-[1] h-auto w-full drop-shadow-sm",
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
      {variant === "all" ? (
        // eslint-disable-next-line @next/next/no-img-element -- static brand SVG from public/
        <img
          src="/brand/flowers-frame.svg"
          alt=""
          draggable={false}
          className={graphicClass}
        />
      ) : (
        <svg
          viewBox={crop[variant]}
          className={graphicClass}
          role="presentation"
          focusable="false"
        >
          <image
            href="/brand/flowers-frame.svg"
            width={371}
            height={131}
            x={0}
            y={0}
          />
        </svg>
      )}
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
