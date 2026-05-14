import { LensComingSoon } from "@/components/design-system/lens-coming-soon";

export default function TokensLensPage() {
  return (
    <LensComingSoon
      lens="Tokens"
      description="Walk the ten token families (color, typography, spacing, radius, shadow, motion, opacity, z-index, breakpoint, icon) with rendered swatches, type specimens, spacing rulers, and per-token usage notes."
      capabilities={[
        "Family selector with live counts pulled from /api/design-system/tokens/families.",
        "Family-specific renderers: color swatches, type specimens, spacing rulers, motion previews.",
        "Surfaces usage_notes prose so designers know when to reach for each token.",
        "Copy-as-code helpers for CSS variables, Tailwind classnames, and Figma token JSON.",
      ]}
    />
  );
}
