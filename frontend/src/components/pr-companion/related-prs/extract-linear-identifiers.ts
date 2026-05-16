/**
 * Pull the Linear ticket identifiers (e.g. `NEURA-500`) out of a PR Companion's
 * `linked_work` list.
 *
 * The PR Companion payload doesn't carry an explicit `kind` discriminator on
 * linked-work entries today — instead we infer Linear-ness via the same rule
 * the source-rail uses (`isLinearLinkedItem` in `pr-companion-page.tsx`):
 * any item whose title, URL, or source-system mentions "linear". We extract
 * the canonical `TEAM-123` identifier from either the URL path or the title.
 *
 * Returned identifiers are unique, uppercased, and validated against
 * `isLinearIdentifier` so downstream SWR fetches never key on garbage.
 */

import type { PrCompanionLinkedItem, PrCompanionSource } from "@/lib/types";
import { isLinearIdentifier } from "@/lib/api/pr-diff";

const LINEAR_ID_IN_TEXT = /\b([A-Z][A-Z0-9]{1,15}-\d{1,7})\b/g;

function ensureArray<T>(value: T[] | null | undefined): T[] {
  return Array.isArray(value) ? value : [];
}

function isLinearItem(item: PrCompanionLinkedItem): boolean {
  const haystack = `${item.title} ${item.url ?? ""} ${ensureArray<PrCompanionSource>(item.sources)
    .map((source) => source.source_system)
    .join(" ")}`.toLowerCase();
  return haystack.includes("linear");
}

function identifiersFromString(value: string | null | undefined): string[] {
  if (!value) return [];
  const matches = value.match(LINEAR_ID_IN_TEXT);
  return matches ? matches.map((m) => m.toUpperCase()) : [];
}

/**
 * Walk the linked-work list and return every Linear identifier referenced.
 * The order of first appearance is preserved so logs / SWR keys are stable
 * across renders of the same payload.
 */
export function extractLinearIdentifiers(
  linkedWork: ReadonlyArray<PrCompanionLinkedItem>
): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of linkedWork) {
    if (!isLinearItem(item)) continue;
    const candidates = [
      ...identifiersFromString(item.url),
      ...identifiersFromString(item.title),
      ...identifiersFromString(item.description),
    ];
    for (const candidate of candidates) {
      if (!isLinearIdentifier(candidate)) continue;
      if (seen.has(candidate)) continue;
      seen.add(candidate);
      out.push(candidate);
    }
  }
  return out;
}
