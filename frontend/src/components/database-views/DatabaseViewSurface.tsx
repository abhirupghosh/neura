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
  getDatabaseRowEvidence,
  getSavedDatabaseViewRows,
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

  React.useEffect(() => {
    if (!activeViewId) return;
    const savedViewId = activeViewId;
    let cancelled = false;
    async function loadRows() {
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
      evidenceByRowId={evidenceState.byRowId}
      loadingEvidenceRowId={evidenceState.loadingRowId}
      onViewChange={handleViewChange}
      onConfigChange={handleConfigChange}
      onCreateView={handleCreateView}
      onCreateAnnotationField={handleCreateAnnotationField}
      onRowEvidenceLoad={handleRowEvidenceLoad}
      onAnnotationValueChange={handleAnnotationValueChange}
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
