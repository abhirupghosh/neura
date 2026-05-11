import type {
  ConversationGraphContext,
  ConversationMessage,
  ConversationPerAskerAddendum,
  ConversationSourcePill,
} from "@/lib/api";
import type { SourceEvidence } from "@/components/ui/source-evidence";

export interface MessageGrounding {
  cited_entity_ids: string[];
  source_pills: ConversationSourcePill[];
  graph_context: ConversationGraphContext | null;
  per_asker_addenda: ConversationPerAskerAddendum[];
  suggested_followups: string[];
}

export function extractMessageGrounding(message: ConversationMessage): MessageGrounding {
  const grounding: MessageGrounding = {
    cited_entity_ids: asStringArray(message.cited_entity_ids),
    source_pills: asSourcePills(message.source_pills),
    graph_context: asGraphContext(message.graph_context),
    per_asker_addenda: asAddenda(message.per_asker_addenda),
    suggested_followups: asStringArray(message.suggested_followups),
  };

  for (const call of message.tool_calls || []) {
    const result = getGraphGroundingResult(call);
    if (!result) continue;

    grounding.cited_entity_ids = uniqueStrings([
      ...grounding.cited_entity_ids,
      ...asStringArray(result.cited_entity_ids),
    ]);
    grounding.source_pills = uniqueSources([
      ...grounding.source_pills,
      ...asSourcePills(result.source_pills),
    ]);
    grounding.graph_context = asGraphContext(result.graph_context) || grounding.graph_context;
    grounding.per_asker_addenda = uniqueAddenda([
      ...grounding.per_asker_addenda,
      ...asAddenda(result.per_asker_addenda),
    ]);
    grounding.suggested_followups = uniqueStrings([
      ...grounding.suggested_followups,
      ...asStringArray(result.suggested_followups),
    ]);
  }

  return grounding;
}

export function isGraphGroundingToolCall(call: Record<string, unknown>) {
  return Boolean(getGraphGroundingResult(call));
}

export function sourcePillToEvidence(source: ConversationSourcePill): SourceEvidence {
  const visibility =
    source.asker_visibility && typeof source.asker_visibility === "object"
      ? source.asker_visibility
      : source.asker_visibility
        ? {
            visible: true,
            label: source.asker_visibility,
            reason: null,
          }
        : null;

  return {
    id: source.id,
    sourceSystem: source.source_system,
    sourceLabel: source.label,
    excerpt: source.excerpt,
    sourceUrl: source.url || undefined,
    confidence: source.confidence ?? undefined,
    askerVisibility: visibility,
  };
}

function getGraphGroundingResult(call: Record<string, unknown>): Record<string, unknown> | null {
  const result = isRecord(call.result) ? call.result : null;
  if (result?.type === "graph.grounding") return result;

  const nested = isRecord(result?.result) ? result.result : null;
  if (nested?.type === "graph.grounding") return nested;

  return null;
}

function asSourcePills(value: unknown): ConversationSourcePill[] {
  if (!Array.isArray(value)) return [];

  return value
    .map((item, index): ConversationSourcePill | null => {
      if (!isRecord(item)) return null;
      const id = asString(item.id) || `source-${index}`;
      const sourceSystem = asString(item.source_system) || asString(item.sourceSystem) || "source";
      const label = asString(item.label) || asString(item.source_label) || sourceSystem;
      const excerpt = asString(item.excerpt) || "";

      return {
        id,
        label,
        source_system: sourceSystem,
        excerpt,
        url: asString(item.url) || asString(item.source_url) || null,
        confidence: asNumber(item.confidence),
        asker_visibility: asAskerVisibility(item.asker_visibility),
      };
    })
    .filter((item): item is ConversationSourcePill => Boolean(item));
}

function asGraphContext(value: unknown): ConversationGraphContext | null {
  if (!isRecord(value)) return null;

  return {
    entities: Array.isArray(value.entities)
      ? value.entities
          .map((item): ConversationGraphContext["entities"][number] | null => {
            if (!isRecord(item)) return null;
            const id = asString(item.id);
            const type = asString(item.type);
            const label = asString(item.label);
            if (!id || !type || !label) return null;

            return {
              id,
              type,
              label,
              subtitle: asString(item.subtitle) || null,
              source_system: asString(item.source_system) || null,
            };
          })
          .filter((item): item is ConversationGraphContext["entities"][number] => Boolean(item))
      : [],
    trace: Array.isArray(value.trace)
      ? value.trace
          .map((item): ConversationGraphContext["trace"][number] | null => {
            if (!isRecord(item)) return null;
            const id = asString(item.id);
            const title = asString(item.title);
            if (!id || !title) return null;

            return {
              id,
              title,
              description: asString(item.description) || null,
              source_system: asString(item.source_system) || null,
              url: asString(item.url) || null,
            };
          })
          .filter((item): item is ConversationGraphContext["trace"][number] => Boolean(item))
      : [],
  };
}

function asAddenda(value: unknown): ConversationPerAskerAddendum[] {
  if (!Array.isArray(value)) return [];

  return value
    .map((item, index): ConversationPerAskerAddendum | null => {
      if (!isRecord(item)) return null;
      const text = asString(item.text);
      if (!text) return null;

      return {
        id: asString(item.id) || `addendum-${index}`,
        text,
        reason: asString(item.reason) || null,
        sources: Array.isArray(item.sources)
          ? item.sources.filter(
              (source): source is ConversationSourcePill | string =>
                typeof source === "string" || isRecord(source)
            )
          : null,
      };
    })
    .filter((item): item is ConversationPerAskerAddendum => Boolean(item));
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && item.length > 0)
    : [];
}

function asAskerVisibility(value: unknown): ConversationSourcePill["asker_visibility"] {
  if (typeof value === "string") return value;
  if (!isRecord(value)) return null;

  return {
    visible: typeof value.visible === "boolean" ? value.visible : null,
    label: asString(value.label) || null,
    reason: asString(value.reason) || null,
  };
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function uniqueStrings(values: string[]) {
  return Array.from(new Set(values));
}

function uniqueSources(values: ConversationSourcePill[]) {
  return Array.from(new Map(values.map((source) => [source.id, source])).values());
}

function uniqueAddenda(values: ConversationPerAskerAddendum[]) {
  return Array.from(new Map(values.map((item) => [item.id, item])).values());
}
