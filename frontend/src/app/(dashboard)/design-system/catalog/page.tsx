import { LensComingSoon } from "@/components/design-system/lens-coming-soon";

export default function CatalogLensPage() {
  return (
    <LensComingSoon
      lens="Catalog"
      description="Browse every block in the design system side-by-side — components, sections, screens, pages, and flows — with live-rendition previews, status badges, and the four prose fields at a glance."
      capabilities={[
        "Filterable grid keyed off the hierarchy (component → section → screen → page → flow).",
        "Hover tile reveals the canonical_prototype image and prose fields.",
        "Status filter (draft / proposed / approved / rejected / deprecated) wired to the topbar.",
        "Quick navigation: click a tile to jump to the Inspector lens for that slug.",
      ]}
    />
  );
}
