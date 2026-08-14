/**
 * SWR-backed hook over the per-user API token collection.
 *
 * Wraps `/api/proxy/me/api-tokens`:
 *   - GET                 → list of active tokens (fingerprint + timestamps, never raw)
 *   - POST { name? }      → mint; returns the raw `token` exactly once
 *   - DELETE /:id         → revoke one token
 *
 * The hook never persists the raw token. Callers are responsible for
 * surfacing the one-shot reveal and dropping the value as soon as the
 * user dismisses it.
 */

"use client";

import { useCallback } from "react";
import useSWR from "swr";

export interface ApiTokenItem {
  id: string;
  name: string;
  fingerprint: string;
  issued_at: string;
  last_used_at: string | null;
}

export interface ApiTokenList {
  tokens: ApiTokenItem[];
  max_tokens: number;
}

export interface MintedApiToken {
  id: string;
  name: string;
  token: string;
  fingerprint: string;
  issued_at: string;
}

const TOKEN_KEY = "/api/proxy/me/api-tokens";

export async function readApiTokenError(
  res: Response,
  fallback: string,
): Promise<Error> {
  const body = await res.text().catch(() => "");
  if (body) {
    try {
      const parsed = JSON.parse(body) as { detail?: unknown };
      if (typeof parsed.detail === "string" && parsed.detail.trim()) {
        return new Error(parsed.detail);
      }
    } catch {
      // not JSON — surface the raw body
    }
    return new Error(body);
  }
  return new Error(`${fallback} (${res.status})`);
}

async function listFetcher(key: string): Promise<ApiTokenList> {
  const res = await fetch(key, { method: "GET" });
  if (!res.ok) {
    throw await readApiTokenError(res, "Failed to load tokens");
  }
  return (await res.json()) as ApiTokenList;
}

export function useApiTokens() {
  const { data, error, isLoading, mutate } = useSWR<ApiTokenList>(
    TOKEN_KEY,
    listFetcher,
    {
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );

  const mint = useCallback(
    async (name?: string): Promise<MintedApiToken> => {
      const res = await fetch(TOKEN_KEY, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name || undefined }),
      });
      if (!res.ok) {
        throw await readApiTokenError(res, "Failed to mint token");
      }
      const minted = (await res.json()) as MintedApiToken;
      await mutate();
      return minted;
    },
    [mutate],
  );

  const revoke = useCallback(
    async (tokenId: string): Promise<void> => {
      const res = await fetch(`${TOKEN_KEY}/${tokenId}`, { method: "DELETE" });
      if (!res.ok) {
        throw await readApiTokenError(res, "Failed to revoke token");
      }
      await mutate();
    },
    [mutate],
  );

  return {
    data,
    isLoading,
    error,
    mint,
    revoke,
    mutate,
  };
}

/** @deprecated Use useApiTokens. Kept as an alias for one cycle. */
export const useApiToken = useApiTokens;
