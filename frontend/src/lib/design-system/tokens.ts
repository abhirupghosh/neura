/**
 * Tokens API — fetcher functions + SWR hook for Phase 11 (Token Library).
 *
 * The Phase 9 backend exposes:
 *
 * ```
 * GET    /api/design-system/tokens/families
 * GET    /api/design-system/tokens/families/{family}
 * POST   /api/design-system/tokens                  body: {family, name, value, description?}
 * PATCH  /api/design-system/tokens/{token_id}       body: {value?, description?, usage_notes?}
 * DELETE /api/design-system/tokens/{token_id}       (hard delete; no status workflow)
 * ```
 *
 * All requests route through `/api/proxy/design-system/...` (handled by
 * `designSystemFetcher` / `designSystemMutate`) so the per-user bearer is
 * injected server-side.
 *
 * Status note: the live `design_tokens` table has no `status` column.
 * The shape we return in the UI tags every row as `approved` for backward
 * compatibility with the SWR-cached preview path. Changing a token's
 * status to `deprecated` is wired to DELETE in the cards; other status
 * transitions are disabled with a tooltip explaining the limitation.
 */

"use client";

import useSWR from "swr";

import { designSystemFetcher, designSystemMutate } from "./fetcher";
import type { BlockStatus, Token, TokenFamily } from "./types";

// ---------- Fetcher helpers ----------

export async function listTokenFamilies(): Promise<TokenFamily[]> {
  const families = await designSystemFetcher<string[]>("/tokens/families");
  return families as TokenFamily[];
}

export async function listTokens(family: TokenFamily): Promise<Token[]> {
  return designSystemFetcher<Token[]>(`/tokens/families/${family}`);
}

export interface TokenCreateInput {
  family: TokenFamily;
  name: string;
  value: Record<string, unknown>;
  description?: string | null;
}

export interface TokenPatchInput {
  value?: Record<string, unknown>;
  description?: string | null;
  usage_notes?: string | null;
}

export async function createToken(input: TokenCreateInput): Promise<Token> {
  return designSystemMutate<Token>("POST", "/tokens", input);
}

export async function patchToken(
  id: string,
  patch: TokenPatchInput,
): Promise<Token> {
  return designSystemMutate<Token>("PATCH", `/tokens/${id}`, patch);
}

export async function deprecateToken(id: string): Promise<void> {
  await designSystemMutate<null>("DELETE", `/tokens/${id}`);
}

// ---------- SWR hook ----------

export interface UseTokensResult {
  tokens: Token[];
  isLoading: boolean;
  error: Error | null;
  mutate: () => Promise<Token[] | undefined>;
}

/**
 * Lazy per-family token loader. Returns a stable shape so callers don't
 * need to special-case `undefined`. The SWR key matches the read path
 * used by other hooks in `hooks.ts` so they share a cache entry.
 */
export function useTokens(family: TokenFamily | null | undefined): UseTokensResult {
  const key = family ? `/tokens/families/${family}` : null;
  const { data, error, isLoading, mutate } = useSWR<Token[]>(
    key,
    designSystemFetcher,
    {
      keepPreviousData: true,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );
  return {
    tokens: data ?? [],
    isLoading: !!isLoading,
    error: (error as Error | undefined) ?? null,
    mutate: () => mutate(),
  };
}

// ---------- Component → Token bindings (NEURA-545) ----------

/**
 * One row from ``GET /api/design-system/components/{slug}/tokens``.
 *
 * Mirrors ``ComponentTokenBinding`` in ``src/neura/design_system/models.py``.
 * The backend denormalises ``token_family`` and ``token_name`` so the
 * Inspector can render a chip without a second token fetch.
 */
export interface ComponentTokenBinding {
  component_id: string;
  token_id: string;
  token_family: string;
  token_name: string;
  prop_name: string;
  created_at: string;
}

/**
 * SWR cache key for the per-component bindings list. Exported so tests
 * and downstream callers can construct it the exact same way without
 * importing private constants.
 */
export function componentTokenBindingsKey(
  slug: string | null | undefined,
): string | null {
  return slug ? `/components/${slug}/tokens` : null;
}

export async function upsertComponentTokenBinding(
  slug: string,
  prop_name: string,
  token_id: string,
): Promise<ComponentTokenBinding> {
  return designSystemMutate<ComponentTokenBinding>(
    "PUT",
    `/components/${slug}/tokens/${encodeURIComponent(prop_name)}`,
    { token_id },
  );
}

export async function deleteComponentTokenBinding(
  slug: string,
  prop_name: string,
): Promise<void> {
  await designSystemMutate<null>(
    "DELETE",
    `/components/${slug}/tokens/${encodeURIComponent(prop_name)}`,
  );
}

export interface UseComponentTokenBindingsResult {
  bindings: ComponentTokenBinding[];
  isLoading: boolean;
  error: Error | null;
  mutate: () => Promise<ComponentTokenBinding[] | undefined>;
}

/**
 * SWR hook for the current (prop → token) bindings on a component.
 *
 * The SWR key matches the backend route exactly so external callers
 * (drop handlers in ``props-panel.tsx``, optimistic-update mutators in
 * the tokens tab) can revalidate via the same key without re-deriving
 * it.
 *
 * Returns the bindings as a stable shape — ``undefined`` data collapses
 * to ``[]`` so consumers don't need to special-case the loading state
 * when they only care about the list.
 */
export function useComponentTokenBindings(
  slug: string | null | undefined,
): UseComponentTokenBindingsResult {
  const key = componentTokenBindingsKey(slug);
  const { data, error, isLoading, mutate } = useSWR<ComponentTokenBinding[]>(
    key,
    designSystemFetcher,
    {
      keepPreviousData: true,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );
  return {
    bindings: data ?? [],
    isLoading: !!isLoading,
    error: (error as Error | undefined) ?? null,
    mutate: () => mutate(),
  };
}

// ---------- Status helpers ----------

export const BLOCK_STATUSES: readonly BlockStatus[] = [
  "draft",
  "proposed",
  "approved",
  "rejected",
  "deprecated",
];

/**
 * Tokens do not have a `status` column server-side. The card UI surfaces a
 * status dropdown for consistency with other blocks but disables every
 * option except `deprecated` (which maps to DELETE).
 */
export function isStatusEditable(status: BlockStatus): boolean {
  return status === "deprecated";
}
