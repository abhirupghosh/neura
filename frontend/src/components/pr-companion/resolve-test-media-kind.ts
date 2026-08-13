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
