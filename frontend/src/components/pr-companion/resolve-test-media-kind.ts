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
 * Safari honors ``<source type>``. After transcode, ``GET /media`` is
 * ``video/mp4`` while the stored row may still say ``video/webm``.
 * Only advertise a type when it is already MP4; otherwise omit it so
 * the browser sniffs the response.
 */
export function companionVideoSourceType(
  contentType: string | null | undefined,
): string | undefined {
  const type = (contentType || "").split(";", 1)[0].trim().toLowerCase();
  return type === "video/mp4" ? "video/mp4" : undefined;
}
