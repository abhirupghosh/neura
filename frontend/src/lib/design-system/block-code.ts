/**
 * Typed helpers for the ``block_code`` REST surface (migration 007 /
 * Phase 2 of the designer-IDE work).
 *
 * Five hierarchy kinds carry source code — components / sections /
 * screens / pages / flows — each with its own per-slug ``/code`` routes.
 * The kind comes through as the singular form (``"component"``) and is
 * mapped to the URL plural (``"components"``) here, mirroring
 * ``_BLOCK_CODE_TABLE`` on the backend.
 *
 * All four helpers go through the same ``/api/proxy/...`` route so the
 * shared ``API_AUTH_TOKEN`` and per-user Better Auth identity ride
 * through without the browser ever seeing a bearer.
 */

import useSWR, { type SWRConfiguration } from "swr";
import {
  buildPath,
  designSystemFetcher,
  designSystemMutate,
} from "./fetcher";
import type {
  BlockCode,
  BlockCodeKind,
  BlockCodeLanguage,
  BlockStatus,
} from "./types";

// Singular ``BlockCodeKind`` → plural URL segment. Mirror of the backend
// ``_BLOCK_CODE_TABLE``; keep both in sync when a new kind starts carrying
// code.
const KIND_PATH: Record<BlockCodeKind, string> = {
  component: "components",
  section: "sections",
  screen: "screens",
  page: "pages",
  flow: "flows",
};

function plural(kind: BlockCodeKind): string {
  return KIND_PATH[kind];
}

/**
 * GET ``/api/design-system/{kind}/{slug}/code`` — current code rows for
 * a block, one per language (0–4 entries).
 */
export async function listBlockCode(
  kind: BlockCodeKind,
  slug: string,
): Promise<BlockCode[]> {
  return designSystemFetcher<BlockCode[]>(`/${plural(kind)}/${slug}/code`);
}

/**
 * GET ``/api/design-system/{kind}/{slug}/code/history`` — every version
 * for a block, optionally filtered to one language. Sorted desc by
 * ``created_at`` on the server side.
 */
export async function listBlockCodeHistory(
  kind: BlockCodeKind,
  slug: string,
  language?: BlockCodeLanguage,
): Promise<BlockCode[]> {
  const path = buildPath(`/${plural(kind)}/${slug}/code/history`, {
    language: language ?? undefined,
  });
  return designSystemFetcher<BlockCode[]>(path);
}

/**
 * GET ``/api/design-system/code/{code_id}`` — single row by uuid.
 */
export async function getBlockCodeById(codeId: string): Promise<BlockCode> {
  return designSystemFetcher<BlockCode>(`/code/${codeId}`);
}

export interface SaveBlockCodeInput {
  source: string;
  status?: BlockStatus;
}

/**
 * PUT ``/api/design-system/{kind}/{slug}/code/{language}`` — upsert a
 * new version of (block, language) code. Requires per-user auth — the
 * proxy attaches the Better Auth session headers, the backend reads
 * ``X-User-Email`` and stamps it as ``created_by``.
 */
export async function saveBlockCode(
  kind: BlockCodeKind,
  slug: string,
  language: BlockCodeLanguage,
  body: SaveBlockCodeInput,
): Promise<BlockCode> {
  return designSystemMutate<BlockCode>(
    "PUT",
    `/${plural(kind)}/${slug}/code/${language}`,
    body,
  );
}

// ---------- SWR keys + hooks ----------

const swrDefaults: SWRConfiguration = {
  keepPreviousData: true,
  revalidateOnFocus: false,
  shouldRetryOnError: false,
};

/**
 * Stable SWR key shape. Keep both list + history keys overlap-free so
 * ``mutate(blockCodeKey.list(...))`` only invalidates the list cache.
 */
export const blockCodeKey = {
  list: (kind: BlockCodeKind, slug: string): readonly [string, string, string] =>
    ["block-code:list", kind, slug] as const,
  history: (
    kind: BlockCodeKind,
    slug: string,
    language?: BlockCodeLanguage,
  ): readonly [string, string, string, string] =>
    ["block-code:history", kind, slug, language ?? "all"] as const,
};

export function useBlockCode(
  kind: BlockCodeKind | null | undefined,
  slug: string | null | undefined,
) {
  return useSWR<BlockCode[]>(
    kind && slug ? blockCodeKey.list(kind, slug) : null,
    () => listBlockCode(kind as BlockCodeKind, slug as string),
    swrDefaults,
  );
}

export function useBlockCodeHistory(
  kind: BlockCodeKind | null | undefined,
  slug: string | null | undefined,
  language?: BlockCodeLanguage,
) {
  return useSWR<BlockCode[]>(
    kind && slug ? blockCodeKey.history(kind, slug, language) : null,
    () =>
      listBlockCodeHistory(kind as BlockCodeKind, slug as string, language),
    swrDefaults,
  );
}
