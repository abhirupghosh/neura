import { LensComingSoon } from "@/components/design-system/lens-coming-soon";

export default function SequencesLensPage() {
  return (
    <LensComingSoon
      lens="Sequences"
      description="Visualize action sequences as branching trees of steps — primary paths, edits, regenerate loops, confidence gates, and Signal 1/2/3 emissions — so designers can review canonical user journeys."
      capabilities={[
        "Render sequence_steps as a node-edge tree with branch_label fan-outs.",
        "Highlight steps that emit Signal 2 (edit) or other learning signals.",
        "Inline preview of the block each step happens on (on_kind / on_id resolution).",
        "Read-only today; action_sequences is mostly empty until the seed handoff ships.",
      ]}
    />
  );
}
