import { GraphLensResponsive } from "@/components/design-system/graph/GraphLensResponsive";

export const metadata = {
  title: "Graph · Design System · Neura",
  description:
    "Hierarchical view of the design system: flows → pages → screens → sections → components.",
};

export default function DesignSystemGraphPage() {
  // The dashboard layout pads non-fullbleed routes with p-6. We pull the
  // canvas back out to the viewport edges so the graph reads as a single
  // full-bleed visualization with overlays, while leaving the shell shared
  // sidebar / header untouched. The responsive wrapper renders an
  // "Open on desktop" placeholder below `lg` so we never mount the heavy
  // GraphCanvas on phones.
  return (
    <div className="-m-6 h-[calc(100vh-0px)] min-h-0">
      <GraphLensResponsive />
    </div>
  );
}
