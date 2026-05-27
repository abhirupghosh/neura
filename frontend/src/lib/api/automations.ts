/**
 * Typed client + SWR hooks for the Automations primitive (project 014,
 * Phase 2).
 *
 * Backed by ``src/neura/server/api_automations.py``. We mirror the
 * Pydantic response models in ``@/types/automations`` and route all
 * requests through the Next.js server-side proxy at ``/api/proxy/*``
 * so the shared ``API_AUTH_TOKEN`` never reaches the browser.
 *
 * Today only one endpoint is consumed: ``GET /automations/runs/{run_id}``
 * — used by the chat workspace to render the run-metadata pill and to
 * recover ``automation_kind`` / ``automation_kind_version`` for older
 * structured-brief messages whose envelope omits the discriminator.
 *
 * Phase 3 (the ``/automations`` list + detail pages) will extend this
 * module with list/detail/run/pause hooks.
 */

import useSWR, { type SWRConfiguration } from "swr";

import type { Automation, AutomationRun } from "@/types/automations";

const STATIC_SWR_OPTS: SWRConfiguration = {
  // Run metadata is immutable once a run has finished. We refresh on
  // tab focus to catch the "queued → succeeded" transition on a
  // run-now flow without polling.
  revalidateOnFocus: true,
  shouldRetryOnError: false,
};

async function fetchJson<T>(path: string): Promise<T> {
  // Match the apiFetch convention in ``frontend/src/lib/api.ts``:
  // SWR keys are written as the FastAPI URL (``/api/...``) and we
  // rewrite to ``/api/proxy/...`` here so the proxy can inject auth.
  const proxyPath = path.startsWith("/api/")
    ? `/api/proxy/${path.slice(5)}`
    : path;
  const res = await fetch(proxyPath, {
    credentials: "include",
    headers: { Accept: "application/json" },
  });
  if (!res.ok) {
    throw new Error(`API ${res.status}: ${path}`);
  }
  return (await res.json()) as T;
}

/**
 * Fetch a single ``AutomationRun`` row. Pass ``null``/``undefined`` to
 * short-circuit the request — used by chat threads that may or may
 * not be backed by a run.
 */
export function useAutomationRun(runId: string | null | undefined) {
  return useSWR<AutomationRun>(
    runId ? `/api/automations/runs/${runId}` : null,
    fetchJson,
    STATIC_SWR_OPTS
  );
}

/**
 * Fetch a single ``Automation`` (parent) row. Used by the chat run
 * pill to display the kind name and link target.
 */
export function useAutomation(automationId: string | null | undefined) {
  return useSWR<Automation>(
    automationId ? `/api/automations/${automationId}` : null,
    fetchJson,
    STATIC_SWR_OPTS
  );
}
