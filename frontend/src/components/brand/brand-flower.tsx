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
}: {
  className?: string;
  /** sm: single crop-ish; lg: full four-flower strip */
  size?: "sm" | "lg";
}) {
  return (
    <div
      className={cn(
        "relative select-none",
        size === "lg" ? "w-full max-w-[560px]" : "w-[200px]",
        className,
      )}
      aria-hidden
    >
      {/* Soft grain texture (website brand) */}
      <div
        className="pointer-events-none absolute inset-[-12%] opacity-[0.22] mix-blend-multiply"
        style={{
          backgroundImage: "url(/brand/grain.png)",
          backgroundSize: "180px 180px",
        }}
      />
      {/* eslint-disable-next-line @next/next/no-img-element -- static brand SVG from public/ */}
      <img
        src="/brand/flowers-frame.svg"
        alt=""
        draggable={false}
        className="brand-flower-sway relative z-[1] h-auto w-full"
      />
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
      <div className="relative z-[1] flex flex-col items-center gap-8 px-8 py-12">
        {children}
      </div>
    </div>
  );
}
