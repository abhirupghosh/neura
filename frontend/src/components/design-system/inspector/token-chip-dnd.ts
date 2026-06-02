/**
 * Custom MIME type for our drag payload. Picked to avoid colliding with
 * any browser-native type; "application/json" would be ambiguous, and
 * "text/plain" would be picked up by random drop zones.
 */
export const DESIGN_SYSTEM_DND_TYPE = "application/x-neura-design-dnd";

export interface TokenDragPayload {
  tokenId: string;
  family: string;
  name: string;
}

/**
 * Parse the `dataTransfer` payload set by a <TokenChip> drag source.
 * Returns `null` for anything malformed; drop handlers should treat
 * `null` as "not our payload, ignore the drop".
 */
export function parseTokenDragPayload(
  dt: DataTransfer | null,
): TokenDragPayload | null {
  if (!dt) return null;
  const raw = dt.getData(DESIGN_SYSTEM_DND_TYPE);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<TokenDragPayload>;
    if (
      typeof parsed?.tokenId === "string" &&
      typeof parsed?.family === "string" &&
      typeof parsed?.name === "string"
    ) {
      return { tokenId: parsed.tokenId, family: parsed.family, name: parsed.name };
    }
  } catch {
    /* swallow */
  }
  return null;
}

/**
 * Cheap predicate for drop handlers: "is a TokenChip currently being
 * dragged?". Avoids parsing the payload because browsers only expose
 * `getData()` on `drop`, while `types` is readable during dragover.
 */
export function dragHasTokenPayload(dt: DataTransfer | null): boolean {
  if (!dt) return false;
  // `DataTransferItemList` doesn't implement `.includes()` in every
  // browser/JSDOM; iterate defensively.
  for (let i = 0; i < dt.types.length; i++) {
    if (dt.types[i] === DESIGN_SYSTEM_DND_TYPE) return true;
  }
  return false;
}
