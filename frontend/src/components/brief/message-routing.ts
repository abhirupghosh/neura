/**
 * Helpers for routing ``ConversationMessage`` rows to the right
 * renderer in the chat thread.
 *
 * Phase 2 of project 014 introduces two new variants:
 *
 *   - ``finish_reason='structured_brief'`` — an assistant message
 *     whose ``tool_calls`` JSONB carries a single envelope
 *     ``{"_kind": "structured_brief", "brief": {...}}``. We route this
 *     to ``<Brief>`` instead of the markdown renderer.
 *   - ``finish_reason='automation_system'`` — persisted as a
 *     ``role='user'`` row but really a corrective system message from
 *     the strike-1 brief retry. We render it as a banner, not a user
 *     bubble.
 *
 * Both helpers are pure so the chat renderer can branch without
 * pulling React or SWR.
 */

import type { ConversationMessage } from "@/lib/api";

import {
  FINISH_REASON_AUTOMATION_SYSTEM,
  FINISH_REASON_STRUCTURED_BRIEF,
  STRUCTURED_BRIEF_KIND,
  type StructuredBriefEnvelope,
} from "@/types/automations";

/**
 * Returns true when the message should be rendered as a structured
 * brief (the message has ``finish_reason='structured_brief'`` and the
 * sentinel envelope is present in ``tool_calls``).
 */
export function isStructuredBriefMessage(message: ConversationMessage): boolean {
  return (
    message.finish_reason === FINISH_REASON_STRUCTURED_BRIEF &&
    extractStructuredBriefEnvelope(message) !== null
  );
}

/**
 * Returns true when the message is a strike-1 corrective system
 * message persisted as ``role='user'`` for transport reasons. The
 * chat renderer should surface it as an inline banner.
 */
export function isAutomationSystemMessage(message: ConversationMessage): boolean {
  return message.finish_reason === FINISH_REASON_AUTOMATION_SYSTEM;
}

/**
 * Find the ``structured_brief`` envelope in a message's ``tool_calls``
 * array. Returns ``null`` if the field is missing or doesn't contain
 * the sentinel — callers can then fall back to the markdown renderer.
 *
 * The envelope is encoded as one element of the ``tool_calls`` list
 * (per the Phase 1 reality note) — we scan for the first element with
 * ``_kind === 'structured_brief'``.
 */
export function extractStructuredBriefEnvelope(
  message: ConversationMessage
): StructuredBriefEnvelope | null {
  const calls = message.tool_calls;
  if (!calls || !Array.isArray(calls)) return null;
  for (const entry of calls) {
    if (
      entry &&
      typeof entry === "object" &&
      (entry as Record<string, unknown>)._kind === STRUCTURED_BRIEF_KIND
    ) {
      const env = entry as unknown as StructuredBriefEnvelope;
      // Defensive: confirm ``brief.blocks`` is shaped right before we
      // hand it to the registry.
      if (
        env.brief &&
        typeof env.brief === "object" &&
        Array.isArray(env.brief.blocks)
      ) {
        return env;
      }
    }
  }
  return null;
}
