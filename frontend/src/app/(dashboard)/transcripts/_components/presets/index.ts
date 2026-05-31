/**
 * Barrel export for the four analytics presets (NEURA-652).
 *
 * Each preset is a thin shell that picks the right `useTelemetryAgg*`
 * hook(s), the right chart, and a small amount of summary text. The
 * page composes them based on `presetKey`.
 */

import type { PresetKey } from "@/lib/composer";

import { FailureMiningPreset } from "./failure-mining";
import { PerEngineerCoachingPreset } from "./per-engineer-coaching";
import { TeamProductivityPreset } from "./team-productivity";
import { ToolSkillRoadmapPreset } from "./tool-skill-roadmap";
import type { PresetProps } from "./preset-shared";

export const PRESET_COMPONENTS: Record<
  PresetKey,
  (props: PresetProps) => React.JSX.Element
> = {
  "tool-skill-roadmap": ToolSkillRoadmapPreset,
  "team-productivity": TeamProductivityPreset,
  "failure-mining": FailureMiningPreset,
  "per-engineer-coaching": PerEngineerCoachingPreset,
};

export {
  FailureMiningPreset,
  PerEngineerCoachingPreset,
  TeamProductivityPreset,
  ToolSkillRoadmapPreset,
};
export type { PresetProps };
