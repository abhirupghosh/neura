/**
 * Typed client for the Neura database-view primitive.
 *
 * All requests go through the Next.js server-side proxy at `/api/proxy/*`.
 */

import useSWR, { type SWRConfiguration } from "swr";

export type DatabaseViewScope = "personal" | "project";

export type DatabaseResourceFamily =
  | "telemetry_session"
  | "telemetry_event"
  | "telemetry_fact"
  | "code_session"
  | "code_session_event"
  | "agent_session"
  | "agent_action"
  | "browser_run";

export type DatabaseFieldValueType =
  | "text"
  | "number"
  | "bool"
  | "datetime"
  | "enum"
  | "json"
  | "relation"
  | "url"
  | "duration"
  | "currency"
  | "artifact_list";

export type DatabaseFieldEditPolicy = "readonly" | "annotation" | "source_writeback";

export interface DatabaseFieldDefinition {
  slug: string;
  label: string;
  resource_family: string;
  value_type: DatabaseFieldValueType;
  source_path: string;
  filter_ops: string[];
  sort_allowed: boolean;
  group_allowed: boolean;
  display_default: boolean;
  edit_policy: DatabaseFieldEditPolicy;
  project_scope_required?: boolean;
  computed?: boolean;
}

export interface DatabaseAnnotationField {
  id: string;
  scope: DatabaseViewScope;
  project_id: string | null;
  owner_user_id: string | null;
  resource_family: DatabaseResourceFamily;
  slug: string;
  label: string;
  value_type: DatabaseFieldValueType;
  validation_json?: Record<string, unknown>;
}

/** V1 layouts: a flat/grouped table, or a grouped Kanban board (A2). */
export type DatabaseViewLayout = "table" | "board";

export interface DatabaseViewDisplayConfig {
  visible_fields?: string[];
  field_order?: string[];
  field_widths?: Record<string, number>;
  density?: "compact" | "comfortable";
  /**
   * When false, grouped sections present in `groups` are still rendered even
   * with zero page-local rows. When true (default), zero-count groups are
   * hidden. Mirrors Linear/Notion "Hide empty groups".
   */
  hide_empty_groups?: boolean;
}

export interface DatabaseViewConfig {
  filters: Record<string, unknown>;
  sorts: DatabaseSortRule[];
  grouping: Record<string, unknown>;
  display: DatabaseViewDisplayConfig;
  layout: DatabaseViewLayout;
}

export interface DatabaseSavedView extends DatabaseViewConfig {
  id: string;
  scope: DatabaseViewScope;
  project_id: string | null;
  owner_user_id: string | null;
  name: string;
  description: string;
  resource_families: DatabaseResourceFamily[];
  created_at?: string | null;
  updated_at?: string | null;
  override?: DatabaseSavedViewOverride | null;
}

export interface DatabaseSavedViewOverride {
  saved_view_id: string;
  user_id: string;
  filter_json?: Record<string, unknown> | null;
  sort_json?: DatabaseSortRule[] | null;
  group_json?: Record<string, unknown> | null;
  display_json?: DatabaseViewDisplayConfig | null;
  layout?: DatabaseViewLayout | null;
}

export interface DatabaseSavedViewPayload {
  name: string;
  description?: string;
  resource_families: DatabaseResourceFamily[];
  filters?: Record<string, unknown>;
  sorts?: DatabaseSortRule[];
  grouping?: Record<string, unknown>;
  display?: DatabaseViewDisplayConfig;
  layout?: DatabaseViewLayout;
}

export interface DatabaseAnnotationFieldPayload {
  scope: DatabaseViewScope;
  project_id?: string | null;
  resource_family: DatabaseResourceFamily;
  slug: string;
  label: string;
  value_type: DatabaseFieldValueType;
  validation?: Record<string, unknown>;
}

export interface DatabaseSortRule {
  field: string;
  direction: "asc" | "desc";
}

export interface DatabaseRow {
  id: string;
  resource_family: DatabaseResourceFamily;
  resource_id: string;
  project_id: string | null;
  values: Record<string, unknown>;
  annotations?: Record<string, unknown>;
}

export interface DatabaseGroupSummary {
  field: string;
  value: string;
  count: number;
}

/**
 * One server-computed facet bucket for a field. Value pickers prefer these
 * over client-derived options because the server counts across the whole
 * result set, not just the rows that happened to load into the current page.
 */
export interface DatabaseFacetValue {
  value: string | number | boolean | null;
  label: string;
  count: number;
}

/** Server-computed facets keyed by field slug (Phase 1, A4). */
export type DatabaseFacets = Record<string, DatabaseFacetValue[]>;

export interface DatabaseRowsResponse {
  rows: DatabaseRow[];
  total: number;
  groups: DatabaseGroupSummary[];
  field_catalog: DatabaseFieldDefinition[];
  annotation_fields?: DatabaseAnnotationField[];
  facets?: DatabaseFacets;
  view?: DatabaseSavedView;
  /**
   * Keyset position after the last row, when more rows follow. Pass it back as
   * `cursor` (same view, same sort) for the next page. A cursor page carries
   * `rows` and `total` only: `groups` and `facets` came with the first page.
   */
  next_cursor?: string | null;
  /**
   * What the response leaves out by design: telemetry events/facts limited to a
   * default window, a project past its linked-session cap, or telemetry rows
   * missing because the telemetry database is unavailable (`partial`).
   */
  notices?: string[];
  /** Telemetry rows are missing (the telemetry database failed); no `next_cursor`. */
  partial?: boolean;
}

export interface DatabaseFieldCatalogResponse {
  resource_families: DatabaseResourceFamily[];
  fields: DatabaseFieldDefinition[];
  annotation_fields: DatabaseAnnotationField[];
}

/**
 * Payload-heavy evidence for a single execution row. The `row` / `events` /
 * `actions` / `test` members are `to_jsonb(...)` projections of raw DB rows, so
 * they stay loosely typed at the API boundary; the per-family renderer narrows
 * them via the typed accessors in `components/database-views/evidence.ts` (which
 * declare the concrete `CodeSessionRow` / `BrowserRunRow` / `TelemetryRow` and
 * timeline shapes against the backend evidence builders).
 */
export interface DatabaseRowEvidence {
  resource_family: DatabaseResourceFamily;
  resource_id: string;
  /** `to_jsonb` of the primary DB row (code_sessions, browser_test_runs, …). */
  row: Record<string, unknown>;
  /** Ordered event rows for session families (code_session, telemetry_session). */
  events?: Record<string, unknown>[];
  /** Ordered action rows for agent_session. */
  actions?: Record<string, unknown>[];
  /** The owning browser_tests definition for a browser_run. */
  test?: Record<string, unknown> | null;
  /** telemetry_session: agent runs it launched, each reached from its page. */
  child_runs?: number;
  /** telemetry_session: where it sits in its spawn tree. */
  lineage?: "root" | "orphan" | "child";
  /** telemetry_session orphan: why no parent page can host it. */
  orphan_reason?: "parent_not_captured" | "automated" | null;
  /** telemetry_event: the session whose page shows the event (its family root). */
  root_session_id?: string | null;
}

const STATIC_SWR_OPTS: SWRConfiguration = {
  revalidateOnFocus: false,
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
  method: "POST" | "PUT" | "PATCH" | "DELETE",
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
  const text = await res.text();
  return (text ? JSON.parse(text) : (undefined as unknown)) as T;
}

function resourceFamilyParams(resourceFamilies: DatabaseResourceFamily[]): URLSearchParams {
  const params = new URLSearchParams();
  for (const family of resourceFamilies) params.append("resource_families", family);
  return params;
}

export function useDatabaseFieldCatalog(
  resourceFamilies: DatabaseResourceFamily[],
  projectId?: string | null,
) {
  const params = resourceFamilyParams(resourceFamilies);
  if (projectId) params.set("project_id", projectId);
  return useSWR<DatabaseFieldCatalogResponse>(
    `/api/database-views/field-catalog?${params.toString()}`,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

export function usePersonalDatabaseViews() {
  return useSWR<{ views: DatabaseSavedView[] }>(
    "/api/database-views",
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

export function useProjectDatabaseViews(projectId: string | null | undefined) {
  return useSWR<{ views: DatabaseSavedView[] }>(
    projectId ? `/api/projects/${projectId}/database-views` : null,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

export function useSavedDatabaseViewRows(
  savedViewId: string | null | undefined,
  limit = 100,
) {
  return useSWR<DatabaseRowsResponse>(
    savedViewId ? `/api/database-views/${savedViewId}/rows?limit=${limit}` : null,
    fetchJson,
    STATIC_SWR_OPTS,
  );
}

export async function getSavedDatabaseViewRows(
  savedViewId: string,
  limit = 100,
  cursor?: string | null,
): Promise<DatabaseRowsResponse> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (cursor) params.set("cursor", cursor);
  return fetchJson<DatabaseRowsResponse>(
    `/api/database-views/${savedViewId}/rows?${params.toString()}`,
  );
}

export async function createPersonalDatabaseView(
  payload: DatabaseSavedViewPayload,
): Promise<DatabaseSavedView> {
  return sendJson<DatabaseSavedView>("/api/database-views", "POST", payload);
}

export async function createProjectDatabaseView(
  projectId: string,
  payload: DatabaseSavedViewPayload,
): Promise<DatabaseSavedView> {
  return sendJson<DatabaseSavedView>(`/api/projects/${projectId}/database-views`, "POST", payload);
}

export async function patchDatabaseView(
  savedViewId: string,
  payload: Partial<DatabaseSavedViewPayload>,
): Promise<DatabaseSavedView> {
  return sendJson<DatabaseSavedView>(`/api/database-views/${savedViewId}`, "PATCH", payload);
}

export async function deleteDatabaseView(savedViewId: string): Promise<void> {
  await sendJson<void>(`/api/database-views/${savedViewId}`, "DELETE");
}

export async function queryDatabaseRows(payload: {
  resource_families: DatabaseResourceFamily[];
  filters?: Record<string, unknown>;
  sorts?: DatabaseSortRule[];
  grouping?: Record<string, unknown>;
  display?: DatabaseViewDisplayConfig;
  project_id?: string | null;
  limit?: number;
  cursor?: string | null;
}): Promise<DatabaseRowsResponse> {
  return sendJson<DatabaseRowsResponse>("/api/database-rows/query", "POST", payload);
}

export async function upsertDatabaseViewOverride(
  savedViewId: string,
  payload: Partial<DatabaseViewConfig>,
): Promise<{ override: DatabaseSavedViewOverride }> {
  return sendJson<{ override: DatabaseSavedViewOverride }>(
    `/api/database-views/${savedViewId}/override`,
    "PUT",
    payload,
  );
}

export async function deleteDatabaseViewOverride(savedViewId: string): Promise<void> {
  await sendJson<void>(`/api/database-views/${savedViewId}/override`, "DELETE");
}

export async function getDatabaseRowEvidence(
  row: Pick<DatabaseRow, "resource_family" | "resource_id">,
  options: { projectId?: string | null; limit?: number } = {},
): Promise<DatabaseRowEvidence> {
  const params = new URLSearchParams();
  if (options.projectId) params.set("project_id", options.projectId);
  if (options.limit) params.set("limit", String(options.limit));
  const qs = params.toString();
  const suffix = qs ? `?${qs}` : "";
  return fetchJson<DatabaseRowEvidence>(
    `/api/database-rows/${row.resource_family}/${row.resource_id}/evidence${suffix}`,
  );
}

export async function createDatabaseAnnotationField(
  payload: DatabaseAnnotationFieldPayload,
): Promise<DatabaseAnnotationField> {
  return sendJson<DatabaseAnnotationField>("/api/database-annotation-fields", "POST", payload);
}

export async function upsertDatabaseAnnotationValue(payload: {
  field_id: string;
  resource_family: DatabaseResourceFamily;
  resource_id: string;
  value: unknown;
}): Promise<Record<string, unknown>> {
  const { field_id, ...body } = payload;
  return sendJson<Record<string, unknown>>(
    `/api/database-annotation-values/${field_id}`,
    "PUT",
    body,
  );
}
