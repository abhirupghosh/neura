/**
 * SWR-backed hook over the per-user API token endpoints.
 *
 * Wraps `/api/proxy/me/api-token`:
 *   - GET    → status of the user's token (fingerprint + issued_at, never raw)
 *   - POST   → mint or rotate; returns the raw `token` exactly once
 *   - DELETE → revoke
 *
 * The hook never persists the raw token. Callers are responsible for
 * surfacing the one-shot reveal and dropping the value as soon as the
 * user dismisses it.
 */

"use client";

import { useCallback } from "react";
import useSWR from "swr";

export interface ApiTokenStatus {
  exists: boolean;
  fingerprint: string | null;
  issued_at: string | null;
}

export interface MintedApiToken {
  token: string;
  fingerprint: string;
  issued_at: string;
}

const TOKEN_KEY = "/api/proxy/me/api-token";

async function statusFetcher(key: string): Promise<ApiTokenStatus> {
  const res = await fetch(key, { method: "GET" });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API ${res.status}`);
  }
  return (await res.json()) as ApiTokenStatus;
}

export function useApiToken() {
  const { data, error, isLoading, mutate } = useSWR<ApiTokenStatus>(
    TOKEN_KEY,
    statusFetcher,
    {
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );

  const mint = useCallback(async (): Promise<MintedApiToken> => {
    const res = await fetch(TOKEN_KEY, { method: "POST" });
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(body || `API ${res.status}`);
    }
    const minted = (await res.json()) as MintedApiToken;
    // Refresh status (fingerprint + issued_at) without persisting the raw token.
    await mutate(
      {
        exists: true,
        fingerprint: minted.fingerprint,
        issued_at: minted.issued_at,
      },
      { revalidate: true },
    );
    return minted;
  }, [mutate]);

  const revoke = useCallback(async (): Promise<void> => {
    const res = await fetch(TOKEN_KEY, { method: "DELETE" });
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(body || `API ${res.status}`);
    }
    await mutate(
      { exists: false, fingerprint: null, issued_at: null },
      { revalidate: true },
    );
  }, [mutate]);

  return {
    data,
    isLoading,
    error,
    mint,
    revoke,
    mutate,
  };
}
