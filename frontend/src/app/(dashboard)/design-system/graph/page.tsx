import { LensComingSoon } from "@/components/design-system/lens-coming-soon";

export default function GraphLensPage() {
  return (
    <LensComingSoon
      lens="Graph"
      description="See the design system as a force-directed network: flows fan into pages, pages compose screens, screens compose sections, sections compose components. Click a node to zoom; click an edge to read its junction row."
      capabilities={[
        "5-level hierarchy (flow → page → screen → section → component) rendered as a graph.",
        "Junction edges expose position, slot_name, and props_override on hover.",
        "Filter by surface (extension / workshop / both) and status.",
        "Cycle detection for action_sequences that loop back to earlier screens.",
      ]}
    />
  );
}
