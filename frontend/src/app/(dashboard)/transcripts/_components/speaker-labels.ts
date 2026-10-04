/**
 * Display labels for an L1 session-text speaker — the one table both the
 * search result cards and the rail's Speaker facet read.
 *
 * Typed `Record<TelemetryTextSpeaker, string>`, so a speaker the backend
 * starts emitting (and the API type gains) fails the build here until it has
 * a label, instead of rendering as "Message" with no facet pill.
 */

import type { TelemetryTextSpeaker } from "@/lib/api/telemetry";

/** In the order a session tends to produce them; the facet keeps this order. */
export const SPEAKER_LABELS: Record<TelemetryTextSpeaker, string> = {
  human: "Human",
  parent_agent: "Brief",
  assistant: "Assistant",
  compaction: "Summary",
  reasoning: "Reasoning",
};

/** Hover copy for the speakers whose label alone is ambiguous. */
export const SPEAKER_TITLES: Partial<Record<TelemetryTextSpeaker, string>> = {
  human: "What a person typed.",
  parent_agent: "A subagent's instructions from the agent that spawned it.",
  compaction: "Context-compaction summaries.",
};

export const SPEAKERS = Object.keys(SPEAKER_LABELS) as TelemetryTextSpeaker[];

/** Label for a speaker the API returned — a value it has no label for reads "Message". */
export function speakerLabel(speaker: string | null | undefined): string {
  return (
    (speaker && (SPEAKER_LABELS as Record<string, string | undefined>)[speaker]) || "Message"
  );
}
