import { LensComingSoon } from "@/components/design-system/lens-coming-soon";

export default function TableLensPage() {
  return (
    <LensComingSoon
      lens="Table"
      description="A power-user grid view across the hierarchy — filter, sort, multi-select, and bulk-compare rows from components, sections, screens, pages, and flows in a single dense table."
      capabilities={[
        "Virtualized table over the union of all block tables (one row per block).",
        "Column toggles for the four prose fields, status, version, and surface.",
        "Range filters on version, created_at, updated_at.",
        "Export selection as CSV or JSON for downstream tooling.",
      ]}
    />
  );
}
