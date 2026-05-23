/**
 * SWR hooks for the NEURA-544 "code views" workbench surface.
 *
 * Three new view kinds — Storybook ``*.stories.tsx`` source, raw
 * canonical ``schema-row`` payload, and the token bindings attached
 * to a component — each get a small typed hook here so the
 * ``<CodeResourceTab>`` doesn't reinvent the SWR plumbing.
 *
 * All routes go through ``/api/proxy/design-system/...`` so the
 * shared ``API_AUTH_TOKEN`` rides through server-side.
 *
 * Public API (DO NOT BREAK without bumping NEURA-544):
 *   - {@link useComponentStories}
 *   - {@link useSchemaRow}
 *   - {@link useToken}
 *   - {@link useTokenValuesForComponent}
 */

"use client";

import useSWR, { type SWRConfiguration } from "swr";

import { designSystemFetcher } from "./fetcher";
import type {
  BlockCodeKind,
  ComponentStories,
  ComponentTokenBinding,
  SchemaRow,
  Token,
} from "./types";

// NEURA-544: the schema-row endpoint mounts under ``/{plural}/{slug}``,
// matching the same plural map ``block-code.ts`` already maintains.
// Keeping a local copy here (rather than reaching across module
// boundaries) keeps this file's dependency surface tiny.
const KIND_PLURAL: Record<BlockCodeKind, string> = {
  component: "components",
  section: "sections",
  screen: "screens",
  page: "pages",
  flow: "flows",
};

const swrDefaults: SWRConfiguration = {
  keepPreviousData: true,
  revalidateOnFocus: false,
  shouldRetryOnError: false,
};

/**
 * Wrap a fetcher that produces ``T | null`` so a 404 collapses to a
 * resolved ``null`` instead of an SWR error. We use this for the
 * per-token resolution under {@link useTokenValuesForComponent} where
 * a single missing token shouldn't poison the whole view.
 */
async function fetchOr404<T>(path: string): Promise<T | null> {
  try {
    return await designSystemFetcher<T>(path);
  } catch (err: unknown) {
    const status = (err as { status?: number } | null)?.status;
    if (status === 404) return null;
    throw err;
  }
}

// ---------------------------------------------------------------------------
// useComponentStories — GET /components/{slug}/stories
// ---------------------------------------------------------------------------

/**
 * Subscribe to the component's Storybook source. Returns SWR's standard
 * shape; the payload mirrors the backend ``ComponentStories`` model.
 *
 * The endpoint returns HTTP 200 with ``exists: false`` when the
 * component has no resolvable stories file, so consumers should branch
 * on ``data.exists`` rather than ``error``.
 */
export function useComponentStories(slug: string | null | undefined) {
  return useSWR<ComponentStories>(
    slug ? `/components/${slug}/stories` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------------------------------------------------------------------------
// useSchemaRow — GET /{plural}/{slug}/schema-row
// ---------------------------------------------------------------------------

/**
 * Subscribe to the raw canonical row + column metadata for a block.
 * The kind picks the plural URL segment (``component`` →
 * ``/components/{slug}/schema-row``).
 */
export function useSchemaRow(
  kind: BlockCodeKind | null | undefined,
  slug: string | null | undefined,
) {
  return useSWR<SchemaRow>(
    kind && slug ? `/${KIND_PLURAL[kind]}/${slug}/schema-row` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------------------------------------------------------------------------
// useToken — GET /tokens/{token_id}
// ---------------------------------------------------------------------------

/**
 * Subscribe to a single Token by uuid. The Tokens code view fans out
 * over a component's bindings and resolves each token through this
 * hook so SWR dedupes shared tokens (e.g. multiple props bound to the
 * same colour token).
 */
export function useToken(tokenId: string | null | undefined) {
  return useSWR<Token>(
    tokenId ? `/tokens/${tokenId}` : null,
    designSystemFetcher,
    swrDefaults,
  );
}

// ---------------------------------------------------------------------------
// useTokenValuesForComponent — bindings + per-token Token rows
// ---------------------------------------------------------------------------

/**
 * One resolved (binding → Token) pair. ``token`` is ``null`` when the
 * binding references a token id that no longer exists (FK violation
 * on the read path — should be rare but not impossible during a
 * design-system migration).
 */
export interface ResolvedComponentTokenBinding {
  binding: ComponentTokenBinding;
  token: Token | null;
}

/**
 * Subscribe to the tokens bound to a component, with each binding
 * resolved to its full Token row. Empty array means the component has
 * no bindings (the Inspector renders an empty-state hint).
 *
 * Implementation note — we deliberately fan the per-token fetches
 * through SWR's cache by keying on ``code-views:component-tokens:<slug>``,
 * so this hook owns the lifecycle of one combined request. That keeps
 * the call site simple (no `useSWR` array dance, no per-render
 * cascading hooks that violate the rules of hooks when bindings come
 * and go).
 */
export function useTokenValuesForComponent(slug: string | null | undefined) {
  return useSWR<ResolvedComponentTokenBinding[]>(
    slug ? ["code-views:component-tokens", slug] : null,
    async () => {
      const bindings = await designSystemFetcher<ComponentTokenBinding[]>(
        `/components/${slug}/tokens`,
      );
      if (bindings.length === 0) return [];
      // Resolve each binding's token; a 404 collapses to ``null`` so a
      // single broken FK doesn't blow up the whole panel.
      const tokens = await Promise.all(
        bindings.map((b) => fetchOr404<Token>(`/tokens/${b.token_id}`)),
      );
      return bindings.map((binding, idx) => ({
        binding,
        token: tokens[idx],
      }));
    },
    swrDefaults,
  );
}
