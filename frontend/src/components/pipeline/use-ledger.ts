"use client";

import useSWRInfinite from "swr/infinite";
import { PLANE_MAX_PAGES, type PlaneQuery } from "@/lib/pipeline";
import type { LedgerPage } from "@/lib/pipeline-types";

export function useLedger<T extends { id: string }>(
  key: string | null,
  query: PlaneQuery,
  fetcher: (query: PlaneQuery) => Promise<LedgerPage<T>>,
) {
  const { data, error, isLoading, isValidating, size, setSize, mutate } =
    useSWRInfinite<LedgerPage<T>>(
      (index, previous: LedgerPage<T> | null) => {
        if (
          !key ||
          index >= PLANE_MAX_PAGES ||
          (previous && previous.next_before === null)
        )
          return null;
        return [
          key,
          query.known_at,
          query.as_of,
          index === 0 ? null : previous?.next_before,
        ];
      },
      ([, , , before]) =>
        fetcher({
          ...query,
          ...(before === null ? {} : { before: before as number }),
        }),
      {
        revalidateOnFocus: false,
        revalidateFirstPage: false,
        shouldRetryOnError: false,
        persistSize: false,
      },
    );
  const rows = [
    ...new Map(
      (data ?? []).flatMap((page) => page.items).map((row) => [row.id, row]),
    ).values(),
  ];
  const last = data?.at(-1);
  const complete = !!last && last.next_before === null && !error;
  const capped = !complete && (data?.length ?? 0) >= PLANE_MAX_PAGES;
  const loading =
    isLoading || isValidating || (!!data && data.length < size && !error);
  return {
    rows,
    error: error as Error | undefined,
    loading,
    complete,
    capped,
    hasMore: !!last && !complete && !capped,
    loadMore: () => setSize(size + 1),
    retry: () => mutate(),
  };
}
