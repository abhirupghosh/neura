"use client";

/**
 * Shared state for the stacked-PR UI (Phase 9 of NEURA-500).
 *
 * Hoisted once at the page root so the sidebar (right-rail), the nav bar
 * (above the diff), and the originating-PR badge (in the file tree +
 * file headers) all consume the same SWR cache key. Without this
 * provider each component would refetch the same `/stack` endpoint
 * independently.
 *
 * The provider is intentionally cheap: it only owns the (owner, repo,
 * number) triple plus the SWR cache. Navigation lives on the consumer
 * side via `useRouter`.
 */

import { createContext, use, useCallback, useMemo } from "react";
import { useRouter } from "next/navigation";
import useSWR from "swr";

import {
  fetchPRStack,
  findCurrentIndex,
  pathForStackEntry,
  type PRStackResponse,
} from "@/lib/pr-stack";

interface PRStackContextValue {
  owner: string;
  repo: string;
  number: number;
  stack: PRStackResponse | undefined;
  isLoading: boolean;
  error: unknown;
  /** Index of the active PR inside `stack.entries`; -1 if unknown. */
  currentIndex: number;
  /** True only when the stack has more than one PR. Convenience flag. */
  hasStack: boolean;
  goPrev: () => void;
  goNext: () => void;
}

const PRStackContext = createContext<PRStackContextValue | null>(null);

export function usePRStack(): PRStackContextValue {
  const ctx = use(PRStackContext);
  if (!ctx) {
    throw new Error("usePRStack must be used inside <PRStackProvider>");
  }
  return ctx;
}

/**
 * Returns the context if a provider is mounted, otherwise null. Used by
 * components that may render outside a stack-aware page (e.g. the file
 * tree and diff file headers, which are also rendered on the bare
 * `/pr/[prNumber]` route).
 */
export function useOptionalPRStack(): PRStackContextValue | null {
  return use(PRStackContext);
}

interface PRStackProviderProps {
  owner: string;
  repo: string;
  number: number;
  children: React.ReactNode;
}

export function PRStackProvider({
  owner,
  repo,
  number,
  children,
}: PRStackProviderProps) {
  const router = useRouter();

  // Same SWR key shape the originating-PR badge logic dedups against.
  const { data, error, isLoading } = useSWR<PRStackResponse>(
    ["pr-stack", owner, repo, number],
    () => fetchPRStack(owner, repo, number),
    { revalidateOnFocus: false }
  );

  const currentIndex = useMemo(() => findCurrentIndex(data), [data]);
  const hasStack = Boolean(data?.entries && data.entries.length > 1);

  const goPrev = useCallback(() => {
    if (!data?.entries || currentIndex <= 0) return;
    const prev = data.entries[currentIndex - 1];
    router.push(pathForStackEntry(owner, repo, prev));
  }, [data, currentIndex, owner, repo, router]);

  const goNext = useCallback(() => {
    if (!data?.entries || currentIndex < 0) return;
    if (currentIndex >= data.entries.length - 1) return;
    const next = data.entries[currentIndex + 1];
    router.push(pathForStackEntry(owner, repo, next));
  }, [data, currentIndex, owner, repo, router]);

  const value = useMemo<PRStackContextValue>(
    () => ({
      owner,
      repo,
      number,
      stack: data,
      isLoading,
      error,
      currentIndex,
      hasStack,
      goPrev,
      goNext,
    }),
    [owner, repo, number, data, isLoading, error, currentIndex, hasStack, goPrev, goNext]
  );

  return (
    <PRStackContext.Provider value={value}>{children}</PRStackContext.Provider>
  );
}
