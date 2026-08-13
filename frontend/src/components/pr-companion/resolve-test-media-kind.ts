import { resolveEvidenceMediaKind } from "@/lib/api/evidence";
import type { PrCompanionTestMedia } from "@/lib/types";

export function resolveTestMediaKind(
  item: PrCompanionTestMedia,
): "image" | "video" | null {
  return resolveEvidenceMediaKind({
    media_kind: item.media_kind,
    content_type: item.content_type,
    url: item.media_url,
    filename: item.media_url,
  });
}

/**
 * Never pin ``<source type>``. After ``transcode.status=ready`` the
 * companion API may advertise ``video/mp4`` while ``GET /media`` still
 * serves the original WebM (missing or oversize ``derived.mp4``).
 * Safari honors type and then refuses that playable fallback. The
 * dedicated player omits type and sniffs ``Content-Type`` instead.
 */
export function companionVideoSourceType(
  _contentType: string | null | undefined,
): string | undefined {
  return undefined;
}
