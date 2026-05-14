import { LensComingSoon } from "@/components/design-system/lens-coming-soon";

export default function DocsLensPage() {
  return (
    <LensComingSoon
      lens="Docs"
      description="Read the v2.2 schema in plain English — every table, every column, every JSON value shape — with deep links into the same materialized-view rows the agent reads at retrieval time."
      capabilities={[
        "Table-by-table walkthrough rendered from the build-time-generated schema-docs.json.",
        "Anchor links keep field references stable across version bumps.",
        "Cross-references: clicking a field of type FK jumps to its target table.",
        "Search across table names and field descriptions.",
      ]}
    />
  );
}
