/**
 * Workbench tabs — state model + React hook for the design-system IDE.
 *
 * NEURA-543 introduces TWO layers of tab management:
 *
 *   1. **Workspace tabs** — top-level lenses (Inspector / Shotgun / Code /
 *      Storybook / Tokens / Screens / Sequences / Graph / Docs / Table).
 *      These map 1:1 to URL segments under `/design-system/<lens>` and are
 *      navigated via Next.js routing. Workspace state IS the URL.
 *
 *   2. **Resource tabs** — browser-style tabs scoped to a single workspace,
 *      letting a designer keep multiple resources open at once (e.g. three
 *      components open in Inspector). Resource state lives in this module
 *      and is mirrored to the URL via `?tabs=` and `?active=` so reloads
 *      and deep-links survive.
 *
 * The state store is a tiny custom React store (no Zustand dependency
 * added — the surface is small enough that `useSyncExternalStore`
 * keeps things simple, type-safe, and SSR-friendly). Each workspace has
 * its own ordered list of open tabs plus an active key.
 *
 * Downstream tasks NEURA-544 (code views), NEURA-545 (token linking), and
 * NEURA-547 (Storybook) read and write through `useWorkbenchTabs()` — do
 * not mutate the store directly.
 */

"use client";

import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/**
 * The top-level design-system workspaces. These match the URL segments
 * under `/design-system/<workspace>`. Adding a new workspace requires
 * an entry here AND a matching route under `app/(dashboard)/design-system/`.
 */
export type WorkspaceId =
  | "catalog"
  | "inspector"
  | "shotgun"
  | "code"
  | "storybook"
  | "tokens"
  | "screens"
  | "sequences"
  | "graph"
  | "docs"
  | "table";

/**
 * A resource tab is one row inside the resource strip. The discriminated
 * union enforces that each kind carries the metadata downstream lenses
 * need (e.g. a `code` tab knows its language; a `token` tab knows its
 * family).
 *
 * Field semantics:
 *   - `kind`   — discriminator. Drives the icon + how `key` is parsed.
 *   - `key`    — STABLE identifier inside a workspace. Used as the
 *                React key, URL token, and dedupe key. Format depends
 *                on kind (see below). Two tabs with the same `key` in
 *                the same workspace are coalesced into one — opening
 *                an already-open resource just activates it.
 *   - `label`  — human-readable, shown on the tab. Falsy values fall
 *                back to `key`.
 *   - `closable` — when false the tab cannot be closed by the user
 *                (e.g. a workspace's "Overview" pinned tab). Defaults
 *                to true.
 *
 * Key formats per kind:
 *   component   → `<slug>`                       e.g. `button`
 *   token       → `<family>:<name>`              e.g. `color:primary-500`
 *   section     → `section:<slug>`               e.g. `section:hero-banner`
 *   screen      → `screen:<slug>`
 *   page        → `page:<slug>`
 *   flow        → `flow:<slug>`
 *   sequence    → `sequence:<slug>`
 *   storybook   → `sb:<componentSlug>`
 *   code        → `code:<componentSlug>:<language>`
 *   custom      → caller-provided; must be unique
 */
export type OpenTab =
  | { kind: "component"; key: string; label: string; closable?: boolean }
  | {
      kind: "token";
      key: string;
      label: string;
      family: string;
      name: string;
      closable?: boolean;
    }
  | { kind: "section"; key: string; label: string; slug: string; closable?: boolean }
  | { kind: "screen"; key: string; label: string; slug: string; closable?: boolean }
  | { kind: "page"; key: string; label: string; slug: string; closable?: boolean }
  | { kind: "flow"; key: string; label: string; slug: string; closable?: boolean }
  | { kind: "sequence"; key: string; label: string; slug: string; closable?: boolean }
  | {
      kind: "storybook";
      key: string;
      label: string;
      componentSlug: string;
      closable?: boolean;
    }
  | {
      kind: "code";
      key: string;
      label: string;
      componentSlug: string;
      language: "jsx" | "tokens" | "schema" | "story";
      closable?: boolean;
    }
  | { kind: "custom"; key: string; label: string; closable?: boolean };

export type OpenTabKind = OpenTab["kind"];

/**
 * Workspace-scoped tab state. The store keys this by `WorkspaceId` so
 * Inspector and Code each keep their own open tabs without colliding.
 */
export interface WorkspaceTabsState {
  tabs: OpenTab[];
  activeKey: string | null;
}

interface StoreSnapshot {
  byWorkspace: Record<WorkspaceId, WorkspaceTabsState>;
}

// ---------------------------------------------------------------------------
// Helpers — key + URL encoding
// ---------------------------------------------------------------------------

/**
 * Build the canonical `key` for an OpenTab from its discriminator + slug.
 * Centralised so callers never construct keys by hand (and downstream
 * tasks can rely on the format).
 */
export function tabKey(
  kind: OpenTabKind,
  parts: { slug?: string; family?: string; name?: string; language?: string },
): string {
  switch (kind) {
    case "component":
      return parts.slug ?? "";
    case "token":
      return `${parts.family ?? ""}:${parts.name ?? ""}`;
    case "section":
      return `section:${parts.slug ?? ""}`;
    case "screen":
      return `screen:${parts.slug ?? ""}`;
    case "page":
      return `page:${parts.slug ?? ""}`;
    case "flow":
      return `flow:${parts.slug ?? ""}`;
    case "sequence":
      return `sequence:${parts.slug ?? ""}`;
    case "storybook":
      return `sb:${parts.slug ?? ""}`;
    case "code":
      return `code:${parts.slug ?? ""}:${parts.language ?? "jsx"}`;
    case "custom":
      return parts.slug ?? "";
  }
}

/**
 * Workspaces where the resource strip is meaningful. Workspaces that
 * are single-surface (e.g. Graph, Docs, Table) opt out — their pages
 * render without the resource strip overhead.
 */
export const RESOURCE_TAB_WORKSPACES: readonly WorkspaceId[] = [
  "inspector",
  "tokens",
  "screens",
  "sequences",
  "code",
  "storybook",
] as const;

export function workspaceSupportsResourceTabs(id: WorkspaceId): boolean {
  return RESOURCE_TAB_WORKSPACES.includes(id);
}

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

const EMPTY_STATE: WorkspaceTabsState = { tabs: [], activeKey: null };

function emptySnapshot(): StoreSnapshot {
  // All workspaces start with no open resource tabs. Lenses register
  // their first tab on mount (`open(...)` from the page component).
  return {
    byWorkspace: {
      catalog: { ...EMPTY_STATE },
      inspector: { ...EMPTY_STATE },
      shotgun: { ...EMPTY_STATE },
      code: { ...EMPTY_STATE },
      storybook: { ...EMPTY_STATE },
      tokens: { ...EMPTY_STATE },
      screens: { ...EMPTY_STATE },
      sequences: { ...EMPTY_STATE },
      graph: { ...EMPTY_STATE },
      docs: { ...EMPTY_STATE },
      table: { ...EMPTY_STATE },
    },
  };
}

type Listener = () => void;

class WorkbenchTabsStore {
  private snapshot: StoreSnapshot = emptySnapshot();
  private listeners = new Set<Listener>();
  // Cached per-workspace snapshots so `useSyncExternalStore`'s
  // identity check doesn't tear down the consumer on every emit.
  private workspaceCache = new Map<WorkspaceId, WorkspaceTabsState>();

  getSnapshot = (): StoreSnapshot => this.snapshot;

  getWorkspace = (id: WorkspaceId): WorkspaceTabsState => {
    const cached = this.workspaceCache.get(id);
    const live = this.snapshot.byWorkspace[id] ?? EMPTY_STATE;
    if (cached === live) return cached;
    this.workspaceCache.set(id, live);
    return live;
  };

  subscribe = (fn: Listener): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  private commit(next: StoreSnapshot) {
    this.snapshot = next;
    this.listeners.forEach((l) => l());
  }

  private mutate(id: WorkspaceId, mut: (s: WorkspaceTabsState) => WorkspaceTabsState) {
    const current = this.snapshot.byWorkspace[id] ?? EMPTY_STATE;
    const nextWorkspace = mut(current);
    if (nextWorkspace === current) return;
    this.commit({
      ...this.snapshot,
      byWorkspace: { ...this.snapshot.byWorkspace, [id]: nextWorkspace },
    });
  }

  open = (id: WorkspaceId, tab: OpenTab, opts?: { activate?: boolean }) => {
    this.mutate(id, (state) => {
      const existingIdx = state.tabs.findIndex((t) => t.key === tab.key);
      const activate = opts?.activate ?? true;
      if (existingIdx >= 0) {
        // Already open — keep the existing entry order, merge any
        // newer label/metadata the caller supplied (the inspector
        // re-opens with the human name once component metadata
        // loads), and optionally activate.
        const existing = state.tabs[existingIdx];
        const labelChanged = existing.label !== tab.label;
        const nextActiveKey =
          activate && state.activeKey !== tab.key ? tab.key : state.activeKey;
        if (!labelChanged && nextActiveKey === state.activeKey) {
          return state;
        }
        const nextTabs = labelChanged
          ? state.tabs.map((t, i) =>
              i === existingIdx ? ({ ...t, label: tab.label } as OpenTab) : t,
            )
          : state.tabs;
        return { tabs: nextTabs, activeKey: nextActiveKey };
      }
      return {
        tabs: [...state.tabs, tab],
        activeKey: activate ? tab.key : state.activeKey ?? tab.key,
      };
    });
  };

  close = (id: WorkspaceId, key: string): { nextActiveKey: string | null } => {
    let nextActiveKey: string | null = null;
    this.mutate(id, (state) => {
      const idx = state.tabs.findIndex((t) => t.key === key);
      if (idx < 0) {
        nextActiveKey = state.activeKey;
        return state;
      }
      const nextTabs = state.tabs.filter((_, i) => i !== idx);
      // Closing the active tab: focus the neighbour to the right
      // (browser convention), or fall back to the left.
      let activeKey = state.activeKey;
      if (activeKey === key) {
        activeKey = nextTabs[idx]?.key ?? nextTabs[idx - 1]?.key ?? null;
      }
      nextActiveKey = activeKey;
      return { tabs: nextTabs, activeKey };
    });
    return { nextActiveKey };
  };

  activate = (id: WorkspaceId, key: string) => {
    this.mutate(id, (state) => {
      if (state.activeKey === key) return state;
      if (!state.tabs.some((t) => t.key === key)) return state;
      return { ...state, activeKey: key };
    });
  };

  closeAll = (id: WorkspaceId) => {
    this.mutate(id, (state) => {
      if (state.tabs.length === 0 && state.activeKey === null) return state;
      return { tabs: [], activeKey: null };
    });
  };

  /**
   * Hydrate a workspace from the URL. Used by `useWorkbenchTabs` when
   * the page loads and the search params describe an existing tab set.
   * Idempotent: if the requested state matches the current state this
   * is a no-op (no listener flush, no re-render).
   */
  hydrate = (id: WorkspaceId, tabs: OpenTab[], activeKey: string | null) => {
    this.mutate(id, (state) => {
      if (state.tabs.length !== tabs.length) return { tabs, activeKey };
      let sameKeys = true;
      for (let i = 0; i < state.tabs.length; i += 1) {
        if (state.tabs[i].key !== tabs[i].key) {
          sameKeys = false;
          break;
        }
      }
      if (sameKeys && state.activeKey === activeKey) return state;
      return { tabs, activeKey };
    });
  };
}

// Module-level singleton. One per browser tab/process — exactly what
// we want: the tabs follow the user across in-app navigations.
const store = new WorkbenchTabsStore();

// Exposed for tests.
export const __workbenchTabsStore = store;

// ---------------------------------------------------------------------------
// URL <-> state encoding
// ---------------------------------------------------------------------------

/**
 * Encode a tab list to the compact `?tabs=` form.
 *
 * Each tab serialises as `<kind>|<key>|<label>` joined by `,`.
 * `label` is URI-encoded so commas inside labels don't split the list.
 * `kind` is omitted when it can be inferred from the `key` prefix
 * (e.g. `section:` → kind=section). Today we always emit the kind for
 * simplicity; future versions may compress.
 */
export function encodeTabsParam(tabs: OpenTab[]): string {
  return tabs
    .map((t) => `${t.kind}|${encodeURIComponent(t.key)}|${encodeURIComponent(t.label)}`)
    .join(",");
}

/**
 * Decode a `?tabs=` value back into OpenTab[]. Malformed entries are
 * silently dropped — URLs are user input and we never want a paste
 * accident to crash the workbench.
 */
export function decodeTabsParam(raw: string | null | undefined): OpenTab[] {
  if (!raw) return [];
  const out: OpenTab[] = [];
  for (const entry of raw.split(",")) {
    const [kind, encodedKey, encodedLabel] = entry.split("|");
    if (!kind || !encodedKey) continue;
    const key = safeDecode(encodedKey);
    const label = safeDecode(encodedLabel ?? "") || key;
    const tab = reconstructTab(kind as OpenTabKind, key, label);
    if (tab) out.push(tab);
  }
  return out;
}

function safeDecode(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

function reconstructTab(
  kind: OpenTabKind,
  key: string,
  label: string,
): OpenTab | null {
  switch (kind) {
    case "component":
      return { kind, key, label };
    case "token": {
      const [family, ...rest] = key.split(":");
      if (!family || rest.length === 0) return null;
      return { kind, key, label, family, name: rest.join(":") };
    }
    case "section":
    case "screen":
    case "page":
    case "flow":
    case "sequence": {
      const slug = key.split(":").slice(1).join(":");
      if (!slug) return null;
      return { kind, key, label, slug };
    }
    case "storybook": {
      const slug = key.split(":").slice(1).join(":");
      if (!slug) return null;
      return { kind, key, label, componentSlug: slug };
    }
    case "code": {
      const parts = key.split(":");
      // `code:<slug>:<language>`
      if (parts.length < 3) return null;
      const language = parts[parts.length - 1] as
        | "jsx"
        | "tokens"
        | "schema"
        | "story";
      if (!["jsx", "tokens", "schema", "story"].includes(language)) return null;
      const componentSlug = parts.slice(1, -1).join(":");
      if (!componentSlug) return null;
      return { kind, key, label, componentSlug, language };
    }
    case "custom":
      return { kind, key, label };
    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Public hook
// ---------------------------------------------------------------------------

/**
 * Return value of {@link useWorkbenchTabs}. Documented separately so
 * downstream lenses (NEURA-544 / 545 / 547) can import the exact shape.
 */
export interface UseWorkbenchTabsResult {
  /** Ordered list of open resource tabs for the current workspace. */
  tabs: OpenTab[];
  /** `key` of the currently-active tab, or `null` if none are open. */
  activeKey: string | null;
  /** Open a tab (or activate it if already open). */
  open: (tab: OpenTab, opts?: { activate?: boolean }) => void;
  /** Close a tab by key. Activates the right neighbour, or the left if it was the rightmost. */
  close: (key: string) => void;
  /** Activate a tab by key. No-op if the tab is not open. */
  activate: (key: string) => void;
  /** Close every tab in the current workspace. */
  closeAll: () => void;
}

/**
 * Subscribe to the resource-tab state for a workspace.
 *
 * Behaviour:
 *  - On mount, reads `?tabs=` and `?active=` from the URL and hydrates
 *    the store (only on the first mount per workspace per session).
 *  - When `tabs` or `activeKey` change, the URL is rewritten via
 *    `router.replace` (no history push — opening tabs should not
 *    pollute the back button).
 *  - All operations are scoped to the supplied `workspaceId`. Two
 *    components passing different ids see independent state.
 *
 * **Public API contract — DO NOT BREAK without bumping NEURA-543.**
 * Downstream agents reading this:
 *
 *   const { tabs, activeKey, open, close, activate } = useWorkbenchTabs("inspector");
 *
 *   // Register a resource on mount:
 *   useEffect(() => {
 *     open({ kind: "component", key: slug, label: name }, { activate: true });
 *   }, [slug, name, open]);
 *
 *   // Read the active tab:
 *   const active = tabs.find((t) => t.key === activeKey);
 *
 * The returned `open`/`close`/`activate`/`closeAll` callbacks are
 * stable across renders (referentially equal as long as `workspaceId`
 * is stable) so they're safe to put in dep arrays.
 *
 * @param workspaceId - The active workspace lens.
 * @param options.syncUrl - When false, disable URL mirroring (default: true).
 *                          Useful for storybook/test contexts where the URL
 *                          is not under the workbench's control.
 */
export function useWorkbenchTabs(
  workspaceId: WorkspaceId,
  options?: { syncUrl?: boolean },
): UseWorkbenchTabsResult {
  const syncUrl = options?.syncUrl ?? true;

  const state = useSyncExternalStore(
    store.subscribe,
    () => store.getWorkspace(workspaceId),
    () => EMPTY_STATE,
  );

  const open = useCallback(
    (tab: OpenTab, opts?: { activate?: boolean }) => store.open(workspaceId, tab, opts),
    [workspaceId],
  );
  const close = useCallback(
    (key: string) => {
      store.close(workspaceId, key);
    },
    [workspaceId],
  );
  const activate = useCallback(
    (key: string) => store.activate(workspaceId, key),
    [workspaceId],
  );
  const closeAll = useCallback(() => store.closeAll(workspaceId), [workspaceId]);

  // -------- URL sync --------
  // We deliberately do NOT depend on Next.js's `useSearchParams` /
  // `useRouter` here so this module stays framework-agnostic for tests.
  // The `WorkbenchUrlSync` component below does the binding once at
  // the layout level.
  useEffect(() => {
    if (!syncUrl) return;
    // No-op — `WorkbenchUrlSync` handles bidirectional binding for the
    // currently-rendered workspace. This effect is left as a hook point
    // for future per-consumer overrides.
  }, [syncUrl]);

  return useMemo(
    () => ({
      tabs: state.tabs,
      activeKey: state.activeKey,
      open,
      close,
      activate,
      closeAll,
    }),
    [state.tabs, state.activeKey, open, close, activate, closeAll],
  );
}

// ---------------------------------------------------------------------------
// URL sync helpers (consumed by `WorkbenchUrlSync` component)
// ---------------------------------------------------------------------------

export function readWorkspaceFromUrl(
  workspaceId: WorkspaceId,
  searchParams: URLSearchParams,
): { tabs: OpenTab[]; activeKey: string | null } {
  void workspaceId; // reserved for future per-workspace URL namespacing
  const tabs = decodeTabsParam(searchParams.get("tabs"));
  const activeRaw = searchParams.get("active");
  const activeKey = activeRaw && tabs.some((t) => t.key === activeRaw) ? activeRaw : tabs[0]?.key ?? null;
  return { tabs, activeKey };
}

export function writeWorkspaceToSearchParams(
  state: WorkspaceTabsState,
  base: URLSearchParams,
): URLSearchParams {
  const next = new URLSearchParams(base);
  if (state.tabs.length === 0) {
    next.delete("tabs");
    next.delete("active");
  } else {
    next.set("tabs", encodeTabsParam(state.tabs));
    if (state.activeKey) next.set("active", state.activeKey);
    else next.delete("active");
  }
  return next;
}

/**
 * Imperative hydration — usable from layout-level binding components.
 * Exposed so the layout's `WorkbenchUrlSync` can seed the store before
 * the first lens render.
 */
export function hydrateWorkspaceTabs(
  workspaceId: WorkspaceId,
  tabs: OpenTab[],
  activeKey: string | null,
): void {
  store.hydrate(workspaceId, tabs, activeKey);
}
