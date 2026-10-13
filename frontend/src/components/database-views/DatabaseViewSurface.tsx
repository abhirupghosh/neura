"use client";

import * as React from "react";

import {
  DatabaseViewTable,
  type DatabaseAnnotationFieldDraft,
} from "./DatabaseViewTable";
import {
  createDatabaseAnnotationField,
  createPersonalDatabaseView,
  createProjectDatabaseView,
  deleteDatabaseView,
  deleteDatabaseViewOverride,
  getDatabaseRowEvidence,
  getSavedDatabaseViewRows,
  patchDatabaseView,
  queryDatabaseRows,
  upsertDatabaseAnnotationValue,
  upsertDatabaseViewOverride,
  useDatabaseFieldCatalog,
  usePersonalDatabaseViews,
  useProjectDatabaseViews,
  type DatabaseResourceFamily,
  type DatabaseRow,
  type DatabaseRowEvidence,
  type DatabaseRowsResponse,
  type DatabaseSavedView,
  type DatabaseSavedViewPayload,
  type DatabaseFieldDefinition,
  type DatabaseViewConfig,
  type DatabaseViewScope,
} from "@/lib/api/database-views";

export interface DatabaseViewSurfaceProps {
  resourceFamilies: DatabaseResourceFamily[];
  projectId?: string | null;
  defaultViewName?: string;
  limit?: number;
}

const DEFAULT_LIMIT = 100;
const EMPTY_ROWS: DatabaseRowsResponse = {
  rows: [],
  total: 0,
  groups: [],
  field_catalog: [],
  annotation_fields: [],
};
const EMPTY_EVIDENCE_BY_ROW_ID: Record<string, DatabaseRowEvidence | undefined> = {};

function defaultConfig(): DatabaseViewConfig {
  return {
    filters: {},
    sorts: [{ field: "started_or_created_at", direction: "desc" }],
    grouping: {},
    display: {},
    layout: "table",
  };
}

function configFromView(view: DatabaseSavedView | null): DatabaseViewConfig {
  if (!view) return defaultConfig();
  return {
    filters: view.filters ?? {},
    sorts: view.sorts ?? [],
    grouping: view.grouping ?? {},
    display: view.display ?? {},
    layout: view.layout ?? "table",
  };
}

/** Structural equality of two view configs (stable JSON, key order ignored). */
function configsEqual(a: DatabaseViewConfig, b: DatabaseViewConfig): boolean {
  return stableStringify(a) === stableStringify(b);
}

function stableStringify(value: unknown): string {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(",")}]`;
  const entries = Object.entries(value as Record<string, unknown>)
    .filter(([, v]) => v !== undefined)
    .sort(([x], [y]) => x.localeCompare(y));
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableStringify(v)}`).join(",")}}`;
}

export function DatabaseViewSurface({
  resourceFamilies,
  projectId = null,
  defaultViewName = "Runs",
  limit = DEFAULT_LIMIT,
}: DatabaseViewSurfaceProps) {
  const personalViews = usePersonalDatabaseViews();
  const projectViews = useProjectDatabaseViews(projectId);
  const catalog = useDatabaseFieldCatalog(resourceFamilies, projectId);
  const [selectedViewId, setSelectedViewId] = React.useState<string | null>(null);
  const [draftConfig, setDraftConfig] = React.useState<{
    key: string;
    value: DatabaseViewConfig;
  } | null>(null);
  const [rowsState, setRowsState] = React.useState<{
    data: DatabaseRowsResponse;
    isLoading: boolean;
  }>({ data: EMPTY_ROWS, isLoading: false });
  const [evidenceState, setEvidenceState] = React.useState<{
    byRowId: Record<string, DatabaseRowEvidence | undefined>;
    loadingRowId: string | null;
  }>({ byRowId: EMPTY_EVIDENCE_BY_ROW_ID, loadingRowId: null });
  const rows = rowsState.data;
  const loadingRows = rowsState.isLoading;
  const [loadingMore, setLoadingMore] = React.useState(false);
  // Bumped whenever a first page is requested: a "Load more" page taken from an
  // older first page is dropped even if the new first page ends at the same
  // cursor (a filter that did not change the first rows).
  const pageGeneration = React.useRef(0);

  const savedViews = React.useMemo(
    () => [
      ...(personalViews.data?.views ?? []),
      ...(projectViews.data?.views ?? []),
    ],
    [personalViews.data?.views, projectViews.data?.views],
  );

  const rowView = rows.view ?? null;
  const preferredView = projectViews.data?.views?.[0] ?? personalViews.data?.views?.[0] ?? null;
  const activeViewId = selectedViewId ?? preferredView?.id ?? null;
  const activeView =
    rowView && rowView.id === activeViewId
      ? rowView
      : savedViews.find((view) => view.id === activeViewId) ?? null;
  const activeConfigKey = activeViewId ?? "__transient__";
  const baseConfig = React.useMemo(() => configFromView(activeView), [activeView]);
  const config = draftConfig?.key === activeConfigKey ? draftConfig.value : baseConfig;

  // The persisted saved view (without the row-effective override applied) — the
  // baseline the "Edited" indicator compares against, and the source for a
  // duplicate. `activeView` may be the override-merged `rowView`, so prefer the
  // raw list entry when present.
  const savedBaseView = React.useMemo(
    () => savedViews.find((view) => view.id === activeViewId) ?? activeView,
    [savedViews, activeViewId, activeView],
  );
  // A project-shared view carries a per-user override when the API surfaced one,
  // or when the row-effective view diverges from the saved baseline (the proxy
  // returns the merged shape under `rows.view`).
  const hasOverride = React.useMemo(() => {
    if (!savedBaseView || savedBaseView.scope !== "project") return false;
    if (savedBaseView.override) return true;
    if (rowView && rowView.id === savedBaseView.id) {
      return !configsEqual(configFromView(rowView), configFromView(savedBaseView));
    }
    return false;
  }, [savedBaseView, rowView]);
  // Local working edits diverge from the saved baseline (drives the indicator).
  const isEdited = React.useMemo(() => {
    if (!activeViewId || !savedBaseView) return false;
    if (draftConfig?.key !== activeConfigKey) return false;
    return !configsEqual(draftConfig.value, configFromView(savedBaseView));
  }, [activeViewId, savedBaseView, draftConfig, activeConfigKey]);

  React.useEffect(() => {
    if (!activeViewId) return;
    const savedViewId = activeViewId;
    let cancelled = false;
    async function loadRows() {
      pageGeneration.current += 1;
      setRowsState((current) => ({ ...current, isLoading: true }));
      try {
        const result = await getSavedDatabaseViewRows(savedViewId, limit);
        if (!cancelled) {
          setRowsState({ data: result, isLoading: true });
        }
      } catch {
        if (!cancelled) setRowsState({ data: EMPTY_ROWS, isLoading: true });
      } finally {
        if (!cancelled) {
          setRowsState((current) => ({ ...current, isLoading: false }));
        }
      }
    }
    void loadRows();
    return () => {
      cancelled = true;
    };
  }, [activeViewId, limit]);

  React.useEffect(() => {
    if (activeViewId) return;
    let cancelled = false;
    async function loadRows() {
      pageGeneration.current += 1;
      setRowsState((current) => ({ ...current, isLoading: true }));
      try {
        const result = await queryDatabaseRows({
          resource_families: resourceFamilies,
          project_id: projectId,
          filters: config.filters,
          sorts: config.sorts,
          grouping: config.grouping,
          display: config.display,
          limit,
        });
        if (!cancelled) {
          setRowsState({ data: result, isLoading: true });
        }
      } catch {
        if (!cancelled) setRowsState({ data: EMPTY_ROWS, isLoading: true });
      } finally {
        if (!cancelled) {
          setRowsState((current) => ({ ...current, isLoading: false }));
        }
      }
    }
    void loadRows();
    return () => {
      cancelled = true;
    };
  }, [activeViewId, config, limit, projectId, resourceFamilies]);

  function handleViewChange(viewId: string) {
    setSelectedViewId(viewId || null);
  }

  async function handleConfigChange(nextConfig: DatabaseViewConfig) {
    pageGeneration.current += 1;
    setDraftConfig({ key: activeConfigKey, value: nextConfig });
    if (!activeViewId) return;
    await upsertDatabaseViewOverride(activeViewId, nextConfig);
    const result = await getSavedDatabaseViewRows(activeViewId, limit);
    setRowsState((current) => ({ ...current, data: result }));
  }

  async function handleCreateView(scope: DatabaseViewScope) {
    const payload = {
      name: scope === "project" ? `${defaultViewName} shared` : `${defaultViewName} personal`,
      resource_families: resourceFamilies,
      filters: config.filters,
      sorts: config.sorts,
      grouping: config.grouping,
      display: config.display,
      layout: config.layout,
    };
    if (scope === "project") {
      if (!projectId) return;
      const created = await createProjectDatabaseView(projectId, payload);
      await projectViews.mutate();
      setSelectedViewId(created.id);
      setDraftConfig({ key: created.id, value: configFromView(created) });
      return;
    }
    const created = await createPersonalDatabaseView(payload);
    await personalViews.mutate();
    setSelectedViewId(created.id);
    setDraftConfig({ key: created.id, value: configFromView(created) });
  }

  async function refreshViewLists() {
    await Promise.all([personalViews.mutate(), projectViews.mutate()]);
  }

  /** Build a create payload from a saved view's current config. */
  function payloadFromView(
    view: DatabaseSavedView,
    name: string,
  ): DatabaseSavedViewPayload {
    const source = view.id === activeViewId ? config : configFromView(view);
    return {
      name,
      resource_families: view.resource_families ?? resourceFamilies,
      filters: source.filters,
      sorts: source.sorts,
      grouping: source.grouping,
      display: source.display,
      layout: source.layout,
    };
  }

  async function handleRenameView(view: DatabaseSavedView, name: string) {
    const updated = await patchDatabaseView(view.id, { name });
    await refreshViewLists();
    setSelectedViewId(updated.id);
  }

  async function handleDuplicateView(view: DatabaseSavedView) {
    // Duplicate from the live config (so in-flight edits carry over). Project
    // views clone as a new project-shared view when the user may edit; otherwise
    // they fork into a personal view — never silently dropping the source scope.
    const cloneAsProject = view.scope === "project" && Boolean(projectId);
    const payload = payloadFromView(view, `${view.name} copy`);
    const created = cloneAsProject
      ? await createProjectDatabaseView(projectId!, payload)
      : await createPersonalDatabaseView(payload);
    await refreshViewLists();
    setSelectedViewId(created.id);
    setDraftConfig({ key: created.id, value: configFromView(created) });
  }

  async function handleDeleteView(view: DatabaseSavedView) {
    await deleteDatabaseView(view.id);
    await refreshViewLists();
    // Drop any draft tied to the deleted view and fall back to the preferred view.
    setDraftConfig((current) => (current?.key === view.id ? null : current));
    setSelectedViewId((current) => (current === view.id ? null : current));
  }

  async function handleResetOverride(view: DatabaseSavedView) {
    pageGeneration.current += 1;
    await deleteDatabaseViewOverride(view.id);
    setDraftConfig((current) => (current?.key === view.id ? null : current));
    const result = await getSavedDatabaseViewRows(view.id, limit);
    setRowsState((current) => ({ ...current, data: result }));
  }

  /**
   * Persist the working edits. Personal views fold the draft into the view
   * definition (PATCH); project views are already auto-persisted as overrides on
   * each edit, so saving simply re-confirms the override and clears the draft.
   */
  async function handleSaveEdits() {
    pageGeneration.current += 1;
    if (!activeViewId || !savedBaseView) return;
    if (savedBaseView.scope === "personal") {
      const updated = await patchDatabaseView(activeViewId, {
        filters: config.filters,
        sorts: config.sorts,
        grouping: config.grouping,
        display: config.display,
        layout: config.layout,
      });
      await personalViews.mutate();
      setDraftConfig({ key: updated.id, value: configFromView(updated) });
    } else {
      await upsertDatabaseViewOverride(activeViewId, config);
      setDraftConfig(null);
      await projectViews.mutate();
    }
    const result = await getSavedDatabaseViewRows(activeViewId, limit);
    setRowsState((current) => ({ ...current, data: result }));
  }

  /** Discard local edits and snap back to the persisted baseline. */
  async function handleResetEdits() {
    pageGeneration.current += 1;
    if (!activeViewId) return;
    setDraftConfig(null);
    const result = await getSavedDatabaseViewRows(activeViewId, limit);
    setRowsState((current) => ({ ...current, data: result }));
  }

  /**
   * Append the next page of the view the rows came from. The server pages by
   * keyset cursor across every family (and both databases), so pages never
   * overlap or skip; a page that lands after the view was reloaded (its cursor
   * is no longer the current one) is dropped.
   */
  async function handleLoadMore() {
    const cursor = rows.next_cursor;
    if (!cursor || loadingMore) return;
    const generation = pageGeneration.current;
    setLoadingMore(true);
    try {
      const next = activeViewId
        ? await getSavedDatabaseViewRows(activeViewId, limit, cursor)
        : await queryDatabaseRows({
            resource_families: resourceFamilies,
            project_id: projectId,
            filters: config.filters,
            sorts: config.sorts,
            grouping: config.grouping,
            display: config.display,
            limit,
            cursor,
          });
      if (pageGeneration.current !== generation) return;
      setRowsState((current) => {
        if (current.data.next_cursor !== cursor) return current;
        const seen = new Set(current.data.rows.map((row) => row.id));
        return {
          ...current,
          data: {
            ...current.data,
            rows: [...current.data.rows, ...next.rows.filter((row) => !seen.has(row.id))],
            total: next.total ?? current.data.total,
            next_cursor: next.next_cursor ?? null,
            // A later page can be partial (the telemetry database went away)
            // or carry its own notice; keep what the first page said too.
            partial: Boolean(current.data.partial || next.partial),
            notices: Array.from(
              new Set([...(current.data.notices ?? []), ...(next.notices ?? [])]),
            ),
          },
        };
      });
    } finally {
      setLoadingMore(false);
    }
  }

  async function handleRowEvidenceLoad(row: DatabaseRow) {
    if (evidenceState.byRowId[row.id]) return;
    setEvidenceState((current) => ({ ...current, loadingRowId: row.id }));
    try {
      const evidence = await getDatabaseRowEvidence(row, {
        projectId: row.project_id ?? projectId,
        limit: 50,
      });
      setEvidenceState((current) => ({
        byRowId: { ...current.byRowId, [row.id]: evidence },
        loadingRowId: current.loadingRowId,
      }));
    } finally {
      setEvidenceState((current) => ({ ...current, loadingRowId: null }));
    }
  }

  async function handleAnnotationValueChange(
    row: DatabaseRow,
    field: DatabaseFieldDefinition,
    value: unknown,
  ) {
    const fieldId = field.slug.startsWith("annotation:") ? field.slug.slice("annotation:".length) : "";
    if (!fieldId) return;
    await upsertDatabaseAnnotationValue({
      field_id: fieldId,
      resource_family: row.resource_family,
      resource_id: row.resource_id,
      value,
    });
    setRowsState((current) => ({
      ...current,
      data: {
        ...current.data,
        rows: current.data.rows.map((item) =>
          item.id === row.id
            ? {
                ...item,
                values: { ...item.values, [field.slug]: value },
                annotations: { ...(item.annotations ?? {}), [fieldId]: value },
              }
            : item,
        ),
      },
    }));
  }

  const fieldCatalog =
    rows.field_catalog.length > 0 ? rows.field_catalog : (catalog.data?.fields ?? []);

  async function handleCreateAnnotationField(field: DatabaseAnnotationFieldDraft) {
    pageGeneration.current += 1;
    const scope = field.scope === "project" && activeView?.project_id ? "project" : "personal";
    const created = await createDatabaseAnnotationField({
      scope,
      project_id: scope === "project" ? activeView?.project_id : null,
      resource_family: field.resource_family,
      slug: slugFromLabel(field.label),
      label: field.label,
      value_type: field.value_type,
      validation: {},
    });
    await catalog.mutate?.();

    const fieldSlug = `annotation:${created.id}`;
    const currentVisible =
      config.display.visible_fields && config.display.visible_fields.length > 0
        ? config.display.visible_fields
        : defaultVisibleFieldSlugs(fieldCatalog);
    const currentOrder =
      config.display.field_order && config.display.field_order.length > 0
        ? config.display.field_order
        : currentVisible;
    const nextVisible = currentVisible.includes(fieldSlug)
      ? currentVisible
      : [...currentVisible, fieldSlug];
    const nextOrder = currentOrder.includes(fieldSlug) ? currentOrder : [...currentOrder, fieldSlug];
    const nextConfig: DatabaseViewConfig = {
      ...config,
      display: {
        ...config.display,
        visible_fields: nextVisible,
        field_order: nextOrder,
      },
    };
    setDraftConfig({ key: activeConfigKey, value: nextConfig });

    if (activeViewId) {
      await upsertDatabaseViewOverride(activeViewId, nextConfig);
    }
    const result = activeViewId
      ? await getSavedDatabaseViewRows(activeViewId, limit)
      : await queryDatabaseRows({
          resource_families: resourceFamilies,
          project_id: projectId,
          filters: nextConfig.filters,
          sorts: nextConfig.sorts,
          grouping: nextConfig.grouping,
          display: nextConfig.display,
          limit,
        });
    setRowsState((current) => ({ ...current, data: result }));
  }

  const tableViews =
    savedViews.length > 0
      ? savedViews.map((view) => (rowView && view.id === rowView.id ? rowView : view))
      : [transientView(defaultViewName, resourceFamilies, config)];

  return (
    <DatabaseViewTable
      resourceFamilies={resourceFamilies}
      fieldCatalog={fieldCatalog}
      rows={rows.rows}
      groups={rows.groups}
      facets={rows.facets}
      total={rows.total}
      savedViews={tableViews}
      activeViewId={activeView?.id ?? activeViewId ?? tableViews[0]?.id ?? null}
      isLoading={loadingRows || personalViews.isLoading || projectViews.isLoading || catalog.isLoading}
      projectViewsAllowed={Boolean(projectId)}
      isEdited={isEdited}
      hasOverride={hasOverride}
      evidenceByRowId={evidenceState.byRowId}
      loadingEvidenceRowId={evidenceState.loadingRowId}
      onViewChange={handleViewChange}
      onConfigChange={handleConfigChange}
      onCreateView={handleCreateView}
      onRenameView={handleRenameView}
      onDuplicateView={handleDuplicateView}
      onDeleteView={handleDeleteView}
      onResetOverride={handleResetOverride}
      onSaveEdits={savedBaseView?.scope === "personal" ? handleSaveEdits : undefined}
      onResetEdits={handleResetEdits}
      onCreateAnnotationField={handleCreateAnnotationField}
      onRowEvidenceLoad={handleRowEvidenceLoad}
      onAnnotationValueChange={handleAnnotationValueChange}
      notices={rows.notices}
      hasMore={Boolean(rows.next_cursor)}
      isLoadingMore={loadingMore}
      onLoadMore={handleLoadMore}
    />
  );
}

function transientView(
  name: string,
  resourceFamilies: DatabaseResourceFamily[],
  config: DatabaseViewConfig,
): DatabaseSavedView {
  return {
    id: "__transient__",
    scope: "personal",
    project_id: null,
    owner_user_id: null,
    name,
    description: "",
    resource_families: resourceFamilies,
    ...config,
  };
}

function slugFromLabel(label: string): string {
  const slug = label
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return slug || "field";
}

function defaultVisibleFieldSlugs(fields: DatabaseFieldDefinition[]): string[] {
  const slugs: string[] = [];
  for (const field of fields) {
    if (field.display_default) slugs.push(field.slug);
  }
  return slugs;
}
