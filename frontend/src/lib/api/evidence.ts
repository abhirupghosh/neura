/**
 * Evidence player API client for ``GET /api/evidence/{id}``.
 *
 * Mirrors ``src/neura/server/api_evidence.py``:
 *
 *   GET /api/evidence/{id}        → EvidenceDetail (metadata + attachments)
 *   GET /api/evidence/{id}/media  → original / derived bytes (Range → 206)
 *
 * All fetches route through the Next.js server-side proxy at
 * ``/api/proxy/*``. The browser never sees an R2 URL — ``<video>`` /
 * ``<img>`` ``src`` must stay on ``evidenceMediaPath(id)``.
 */

import useSWR from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

const PR_EVIDENCE_ID_PREFIX = "pr-evidence-";

export type EvidenceKind =
  | "screenshot"
  | "video"
  | "log"
  | "json"
  | "html"
  | "other"
  | string;

export type EvidenceStatus = "pending" | "ready" | "failed" | string;

export type EvidenceLinkKind =
  | "github_pr"
  | "github_issue"
  | "github_branch"
  | string;

export type EvidenceMediaKind = "image" | "video";

export interface EvidenceAttachment {
  id: string;
  evidence_id: string;
  kind: EvidenceLinkKind;
  repo: string;
  pr_number: number | null;
  issue_number: number | null;
  branch: string | null;
  created_at: string;
}

export interface EvidenceTranscode {
  status?: string;
  mp4_r2_key?: string;
  [key: string]: unknown;
}

/** One row of ``GET /api/evidence/{id}``. */
export interface EvidenceDetail {
  id: string;
  kind: EvidenceKind;
  status: EvidenceStatus;
  /** Present when the API includes the workbench title column. */
  title?: string | null;
  filename: string;
  content_type: string;
  size_bytes: number;
  metadata: Record<string, unknown>;
  player_url: string;
  attachments: EvidenceAttachment[];
  transcode: EvidenceTranscode | null;
  created_at: string;
}

export class EvidenceApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "EvidenceApiError";
  }
}

async function fetcher<T>(path: string): Promise<T> {
  return fetcherWithRetry<T, EvidenceApiError>(
    path,
    (status, body) => new EvidenceApiError(status, body),
  );
}

/** Metadata URL. Exported so SWR keys and ``getEvidence`` stay identical. */
export function evidencePath(id: string): string {
  return `/api/proxy/evidence/${encodeURIComponent(id)}`;
}

/**
 * Same-origin media stream. Never substitute an R2 / CDN URL — the
 * generic proxy used to ``text()``-decode this and corrupt the bytes.
 */
export function evidenceMediaPath(id: string, cacheKey?: string | null): string {
  const path = `/api/proxy/evidence/${encodeURIComponent(id)}/media`;
  if (cacheKey) {
    return `${path}?v=${encodeURIComponent(cacheKey)}`;
  }
  return path;
}

export async function getEvidence(id: string): Promise<EvidenceDetail> {
  return fetcher<EvidenceDetail>(evidencePath(id));
}

export const EVIDENCE_PENDING_POLL_MS = 3_000;

/** Poll while ffmpeg is in flight so a parked tab can switch to MP4. */
export function evidenceRefreshInterval(
  data: EvidenceDetail | undefined,
): number {
  return data?.transcode?.status === "pending" ? EVIDENCE_PENDING_POLL_MS : 0;
}

/** One evidence row. Pass ``null`` to skip fetching. */
export function useEvidence(id: string | null) {
  return useSWR<EvidenceDetail, EvidenceApiError>(
    id ? evidencePath(id) : null,
    fetcher,
    {
      revalidateOnFocus: true,
      refreshInterval: evidenceRefreshInterval,
    },
  );
}

export function evidenceDisplayTitle(
  evidence: Pick<EvidenceDetail, "title" | "filename" | "metadata">,
): string {
  if (typeof evidence.title === "string" && evidence.title.trim()) {
    return evidence.title.trim();
  }
  const metaTitle = evidence.metadata?.title;
  if (typeof metaTitle === "string" && metaTitle.trim()) {
    return metaTitle.trim();
  }
  return evidence.filename;
}

/**
 * Companion media cards use ``id="pr-evidence-{uuid}"``. Deep links are
 * ``/pr/r/{owner}/{repo}/{n}#evidence-{uuid}``, so strip the prefix.
 */
export function evidenceAnchorId(itemId: string): string {
  const raw = itemId.startsWith(PR_EVIDENCE_ID_PREFIX)
    ? itemId.slice(PR_EVIDENCE_ID_PREFIX.length)
    : itemId;
  return `evidence-${raw}`;
}

export interface ResolveEvidenceMediaKindInput {
  media_kind?: string | null;
  kind?: string | null;
  content_type?: string | null;
  url?: string | null;
  filename?: string | null;
}

/**
 * Resolve whether a row should render as ``<img>`` or ``<video>``.
 *
 * Order: explicit ``media_kind``, content-type (png/jpeg/jpg/webp +
 * webm/mp4, then image/* / video/*), then filename / URL extensions,
 * then the workbench ``kind`` (screenshot / video).
 */
export function resolveEvidenceMediaKind(
  item: ResolveEvidenceMediaKindInput,
): EvidenceMediaKind | null {
  if (item.media_kind === "image" || item.media_kind === "video") {
    return item.media_kind;
  }

  const contentType = (item.content_type || "").split(";", 1)[0].trim().toLowerCase();
  if (
    contentType === "image/png" ||
    contentType === "image/jpeg" ||
    contentType === "image/jpg" ||
    contentType === "image/webp"
  ) {
    return "image";
  }
  if (contentType === "video/webm" || contentType === "video/mp4") {
    return "video";
  }
  if (contentType.startsWith("image/")) return "image";
  if (contentType.startsWith("video/")) return "video";

  const path = item.url || item.filename || "";
  if (/\.(?:png|jpe?g|webp)(?:[?#]|$)/i.test(path)) return "image";
  if (/\.(?:webm|mp4)(?:[?#]|$)/i.test(path)) return "video";

  if (item.kind === "screenshot") return "image";
  if (item.kind === "video") return "video";
  return null;
}
