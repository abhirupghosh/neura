"use client";

import { useCallback, useEffect, useMemo } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import {
  resolveUserScope,
  useCanViewOthers,
  useProductivityCapabilities,
  useProductivityOwnUserId,
  useProductivityPeople,
  type ProductivityWindow,
} from "@/lib/api/productivity";
import {
  parseFilters,
  resolveWindow,
  serializeFilters,
  type ProductivityFilters,
  type TrendsState,
} from "@/lib/productivity-filters";

/** Query key set when foreign ids were stripped, so the banner survives the rewrite. */
export const SCOPED_NOTICE_KEY = "scoped";

export interface ProductivityFiltersApi {
  /** Filters after scope clamping — what every query must use. */
  filters: ProductivityFilters;
  window: ProductivityWindow;
  /** Current query string (for keys owned by a page, e.g. trends). */
  searchParams: URLSearchParams;
  canViewOthers: boolean;
  ownUserId: string | undefined;
  /** Capability probe has answered (data or error). Gate data hooks on it. */
  ready: boolean;
  /** A non-admin URL named someone else; it was not applied. */
  scopeNotice: boolean;
  setFilters: (patch: Partial<ProductivityFilters>, trends?: TrendsState) => void;
  /** Query string carrying only the shared filters (for tab links). */
  sharedQuery: string;
}

/**
 * The single choke point for `/productivity/*` URL state. Parses the
 * query, clamps the people scope to what the capability probe allows
 * (fail closed), and — once a non-admin is confirmed — rewrites a URL
 * that names anyone else so the foreign ids leave the address bar too.
 */
export function useProductivityFilters(): ProductivityFiltersApi {
  const router = useRouter();
  const pathname = usePathname() ?? "/productivity";
  const sp = useSearchParams();
  const spString = sp.toString();
  const searchParams = useMemo(() => new URLSearchParams(spString), [spString]);

  const caps = useProductivityCapabilities();
  const canViewOthers = useCanViewOthers();
  const ownUserId = useProductivityOwnUserId();
  const ready = caps.data !== undefined || caps.error !== undefined;
  const confirmedNonAdmin = !caps.error && caps.data !== undefined && !canViewOthers;

  const raw = useMemo(() => parseFilters(searchParams), [searchParams]);
  const { scope, dropped } = resolveUserScope(raw.people, canViewOthers, ownUserId);
  const scopeKey = JSON.stringify(scope);
  const filters = useMemo<ProductivityFilters>(
    () => ({ ...raw, people: JSON.parse(scopeKey) }),
    [raw, scopeKey],
  );

  // `resolveWindow` floors "now" to the hour, so the key is stable
  // across re-renders within the hour.
  const window = useMemo(() => resolveWindow(filters), [filters]);

  // Strip foreign ids from the URL once we *know* the caller is not an
  // admin. While the probe is loading we keep them: an admin's shared
  // link must survive the first render.
  useEffect(() => {
    if (!confirmedNonAdmin || !dropped) return;
    const qs = serializeFilters({ ...raw, people: { kind: "self" } }, undefined, searchParams);
    qs.set(SCOPED_NOTICE_KEY, "1");
    router.replace(`${pathname}?${qs.toString()}`, { scroll: false });
  }, [confirmedNonAdmin, dropped, raw, searchParams, pathname, router]);

  const setFilters = useCallback(
    (patch: Partial<ProductivityFilters>, trends?: TrendsState) => {
      const base = ready ? filters : raw;
      const qs = serializeFilters({ ...base, ...patch }, trends, searchParams);
      qs.delete(SCOPED_NOTICE_KEY);
      const q = qs.toString();
      router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
    },
    [ready, filters, raw, searchParams, pathname, router],
  );

  const sharedQuery = useMemo(() => serializeFilters(filters).toString(), [filters]);

  return {
    filters,
    window,
    searchParams,
    canViewOthers,
    ownUserId,
    ready,
    scopeNotice: dropped || searchParams.get(SCOPED_NOTICE_KEY) === "1",
    setFilters,
    sharedQuery,
  };
}

/** Display names for user ids: "You" for the caller, "Everyone" for `ALL`. */
export function usePersonLabel(ownUserId: string | undefined): (userId: string) => string {
  const { data } = useProductivityPeople();
  return useMemo(() => {
    const byId = new Map((data?.people ?? []).map((p) => [p.user_id, p]));
    return (userId: string) => {
      if (userId === "ALL") return "Everyone";
      if (ownUserId && userId === ownUserId) return "You";
      const p = byId.get(userId);
      if (p?.display_name) return p.display_name;
      if (p?.email) return p.email.split("@")[0];
      return userId.slice(0, 8);
    };
  }, [data, ownUserId]);
}
