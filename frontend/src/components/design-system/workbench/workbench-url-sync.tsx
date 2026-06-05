/**
 * Bidirectional URL <-> workbench-tabs binding.
 *
 * Mounted once at the design-system layout level. It:
 *   1. Resolves the active `WorkspaceId` from the current pathname.
 *   2. Hydrates the store from `?tabs=` / `?active=` on first mount or
 *      whenever the workspace changes.
 *   3. Mirrors store changes back to the URL via `router.replace`,
 *      debounced via `requestAnimationFrame` to coalesce bursts (e.g.
 *      opening multiple tabs in sequence).
 *
 * Lives in its own component so the layout stays a thin wrapper and
 * tests for the store can run without Next.js routing.
 */
"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { useEffect, useRef } from "react";
import { useSyncExternalStore } from "react";

import {
  __workbenchTabsStore as store,
  encodeTabsParam,
  hydrateWorkspaceTabs,
  readWorkspaceFromUrl,
  workspaceSupportsResourceTabs,
  type WorkspaceTabsState,
  type WorkspaceId,
} from "@/lib/design-system/workbench-tabs";
import { resolveWorkspaceFromPath } from "./workspace-path";

const EMPTY_WORKSPACE_TABS_STATE: WorkspaceTabsState = { tabs: [], activeKey: null };

export function WorkbenchUrlSync() {
  return (
    <Suspense fallback={null}>
      <WorkbenchUrlSyncInner />
    </Suspense>
  );
}

function WorkbenchUrlSyncInner() {
  const pathname = usePathname() ?? "";
  const router = useRouter();
  const searchParams = useSearchParams();

  const workspaceId = resolveWorkspaceFromPath(pathname);

  // ---- Hydrate on workspace change ----
  const hydratedFor = useRef<WorkspaceId | null>(null);
  useEffect(() => {
    if (!workspaceId) return;
    if (!workspaceSupportsResourceTabs(workspaceId)) return;
    if (hydratedFor.current === workspaceId) return;
    const params = new URLSearchParams(searchParams?.toString() ?? "");
    const { tabs, activeKey } = readWorkspaceFromUrl(workspaceId, params);
    hydrateWorkspaceTabs(workspaceId, tabs, activeKey);
    hydratedFor.current = workspaceId;
  }, [workspaceId, searchParams]);

  // ---- Mirror state -> URL ----
  // We subscribe to the active workspace's slice so changes anywhere
  // else in the store don't trigger router.replace bursts.
  const slice = useSyncExternalStore(
    store.subscribe,
    () =>
      workspaceId ? store.getWorkspace(workspaceId) : EMPTY_WORKSPACE_TABS_STATE,
    () => EMPTY_WORKSPACE_TABS_STATE,
  );

  // Hold the latest searchParams in a ref so the mirror effect can read
  // them without listing them as a dependency (adding them would cause an
  // infinite loop: replace → new searchParams → effect reruns → replace…).
  const searchParamsRef = useRef(searchParams);
  useEffect(() => {
    searchParamsRef.current = searchParams;
  });

  const rafRef = useRef<number | null>(null);
  const lastWrittenRef = useRef<string>("");
  useEffect(() => {
    if (!workspaceId) return;
    if (!workspaceSupportsResourceTabs(workspaceId)) return;
    if (hydratedFor.current !== workspaceId) return; // wait for hydration first

    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = requestAnimationFrame(() => {
      const base = new URLSearchParams(searchParamsRef.current?.toString() ?? "");
      if (slice.tabs.length === 0) {
        base.delete("tabs");
        base.delete("active");
      } else {
        base.set("tabs", encodeTabsParam(slice.tabs));
        if (slice.activeKey) base.set("active", slice.activeKey);
        else base.delete("active");
      }
      const qs = base.toString();
      const nextUrl = qs ? `${pathname}?${qs}` : pathname;
      // Dedupe — avoid telling Next.js to replace with the same URL.
      if (nextUrl === lastWrittenRef.current) return;
      lastWrittenRef.current = nextUrl;
      router.replace(nextUrl, { scroll: false });
    });

    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [workspaceId, slice.tabs, slice.activeKey, pathname, router]);

  return null;
}
