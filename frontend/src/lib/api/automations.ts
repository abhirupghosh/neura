/**
 * Typed client + SWR hooks for the Automations primitive (project 014).
 *
 * Phase 2 shipped the read hooks the chat workspace needs for the
 * brief renderer + run pill. Phase 3 (NEURA-614) adds the management
 * surface — list/detail/create/patch/run-now/kinds — consumed by the
 * ``/automations`` pages.
 *
 * All requests go through the Next.js server-side proxy at
 * ``/api/proxy/*`` so ``API_AUTH_TOKEN`` never reaches the browser.
 */

import useSWR, { type SWRConfiguration } from "swr";

import type {
  Automation,
  AutomationCreatePayload,
  AutomationKindsResponse,
  AutomationListFilters,
  AutomationPatchPayload,
  AutomationRun,
  KindDefaultsResponse,
  RunNowResponse,
} from "@/types/automations";

const STATIC_SWR_OPTS: SWRConfiguration = {
  revalidateOnFocus: true,
  shouldRetryOnError: false,
};

function proxyPath(path: string): string {
  return path.startsWith("/api/") ? `/api/proxy/${path.slice(5)}` : path;
}

async function fetchJson<T>(path: string): Promise<T> {
  const res = await fetch(proxyPath(path), {
    credentials: "include",
    headers: { Accept: "application/json" },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(body || `API ${res.status}: ${path}`);
  }
  return (await res.json()) as T;
}

async function sendJson<T>(
  path: string,
  method: "POST" | "PATCH" | "DELETE",
  body?: unknown,
): Promise<T> {
  const res = await fetch(proxyPath(path), {
    method,
    credentials: "include",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(text || `API ${res.status}: ${method} ${path}`);
  }
  // 202 / 204 responses may carry no body.
  const text = await res.text();
  return (text ? JSON.parse(text) : (undefined as unknown)) as T;
}

// ---------------------------------------------------------------------------
// Read hooks
// ---------------------------------------------------------------------------

export function useAutomationRun(runId: string | null | undefined) {
  return useSWR<AutomationRun>(
    runId ? `/api/automations/runs/${runId}` : null,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

export function useAutomation(automationId: string | null | undefined) {
  return useSWR<Automation>(
    automationId ? `/api/automations/${automationId}` : null,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

function buildListKey(filters: AutomationListFilters | undefined): string {
  const params = new URLSearchParams();
  if (filters?.scope) params.set("scope", filters.scope);
  if (filters?.paused !== undefined) params.set("paused", String(filters.paused));
  const q = params.toString();
  return q ? `/api/automations?${q}` : "/api/automations";
}

/**
 * List automations visible to the calling user. Filters are passed as
 * query params; ``swr`` keys the cache on the full URL so re-filtering
 * doesn't re-fetch when results are already cached.
 */
export function useAutomations(filters?: AutomationListFilters) {
  return useSWR<Automation[]>(buildListKey(filters), fetchJson, STATIC_SWR_OPTS);
}

/** Run history for a single automation. ``null`` short-circuits. */
export function useAutomationRuns(automationId: string | null | undefined) {
  return useSWR<AutomationRun[]>(
    automationId ? `/api/automations/${automationId}/runs` : null,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

/** List of registered ``AutomationKind`` entries — backs the create-form picker. */
export function useKinds() {
  return useSWR<AutomationKindsResponse>(
    "/api/automations/_kinds",
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

/**
 * Pull defaults + ``inputs_schema`` for ``(kind, version)``. Drives the
 * auto-generated create form. Passing ``null`` short-circuits — handy
 * while the user is still picking a kind.
 */
export function useKindDefaults(
  kind: string | null | undefined,
  version: number | null | undefined,
) {
  return useSWR<KindDefaultsResponse>(
    kind && version ? `/api/automations/_defaults/${kind}/${version}` : null,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

// ---------------------------------------------------------------------------
// Mutations (no SWR cache invalidation here — the page-level component
// passes a ``mutate`` from useSWR when it wants to refresh).
// ---------------------------------------------------------------------------

export async function createAutomation(
  payload: AutomationCreatePayload,
): Promise<Automation> {
  return sendJson<Automation>("/api/automations", "POST", payload);
}

export async function patchAutomation(
  id: string,
  payload: AutomationPatchPayload,
): Promise<Automation> {
  return sendJson<Automation>(`/api/automations/${id}`, "PATCH", payload);
}

export async function runNowAutomation(id: string): Promise<RunNowResponse> {
  return sendJson<RunNowResponse>(`/api/automations/${id}/run`, "POST");
}
