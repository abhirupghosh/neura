"use client";

import * as React from "react";
import {
  ArrowDownAZ,
  ArrowDownZA,
  Columns3,
  Filter,
  Group,
  LayoutGrid,
  ListFilter,
  PanelRightOpen,
  Plus,
  RotateCcw,
  Rows3,
  Save,
  Search,
  SlidersHorizontal,
  Table2,
  Type,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import type {
  DatabaseFacets,
  DatabaseFieldDefinition,
  DatabaseFieldValueType,
  DatabaseGroupSummary,
  DatabaseResourceFamily,
  DatabaseRow,
  DatabaseRowEvidence,
  DatabaseSavedView,
  DatabaseSortRule,
  DatabaseViewConfig,
  DatabaseViewDisplayConfig,
  DatabaseViewLayout,
  DatabaseViewScope,
} from "@/lib/api/database-views";
import { CellValue } from "./cell";
import {
  formatCurrency,
  formatDuration,
  formatFieldValue,
  formatResourceFamilyLabel,
  formatValue,
} from "./format";
import { ColumnReorderList } from "./ColumnReorderList";
import { DatabaseBoard } from "./DatabaseBoard";
import { GroupedGrid } from "./GroupedGrid";
import { RowEvidence } from "./RowEvidence";
import { ViewTabMenu } from "./ViewTabMenu";
import { partitionRowsIntoGroups, type RowGroup } from "./grouping";
import { DatabaseFilterBuilder, FieldPickerButton } from "./DatabaseFilterBuilder";
import {
  countFilterLeaves,
  facetsToOptions,
  flattenFilterChips,
  formatFilterValue,
  isFilterPrimitive,
  operatorLabel,
  operatorNeedsValue,
  optionKey,
  parseFilterTree,
  removeLeafById,
  resolveValueOptions,
  serializeFilterTree,
  type FilterChip,
  type FilterGroup,
  type FilterPrimitive,
  type FilterValueOption,
  type FilterValueOptionsByField,
} from "./filter-tree";

type ToolbarPanel = "fields" | "filters" | "sorts" | "grouping" | "display" | null;

export interface DatabaseAnnotationFieldDraft {
  scope: DatabaseViewScope;
  resource_family: DatabaseResourceFamily;
  label: string;
  value_type: DatabaseFieldValueType;
}

export interface DatabaseViewTableProps {
  resourceFamilies: DatabaseResourceFamily[];
  fieldCatalog: DatabaseFieldDefinition[];
  rows: DatabaseRow[];
  savedViews: DatabaseSavedView[];
  activeViewId?: string | null;
  groups?: DatabaseGroupSummary[];
  /** Server-computed value facets per field slug; preferred over client options. */
  facets?: DatabaseFacets;
  total?: number;
  isLoading?: boolean;
  projectViewsAllowed?: boolean;
  /** True when the active view's working config differs from its saved baseline. */
  isEdited?: boolean;
  /** True when the active project-shared view carries a per-user override. */
  hasOverride?: boolean;
  evidenceByRowId?: Record<string, DatabaseRowEvidence | undefined>;
  loadingEvidenceRowId?: string | null;
  onViewChange?: (viewId: string) => void;
  onConfigChange?: (config: DatabaseViewConfig) => void;
  onCreateView?: (scope: DatabaseViewScope) => void;
  onRenameView?: (view: DatabaseSavedView, name: string) => void;
  onDuplicateView?: (view: DatabaseSavedView) => void;
  onDeleteView?: (view: DatabaseSavedView) => void;
  onResetOverride?: (view: DatabaseSavedView) => void;
  /** Persist the current working config (update view or write override). */
  onSaveEdits?: () => void;
  /** Discard the working config and snap back to the persisted baseline. */
  onResetEdits?: () => void;
  onCreateAnnotationField?: (field: DatabaseAnnotationFieldDraft) => Promise<void> | void;
  onRowEvidenceLoad?: (row: DatabaseRow) => void;
  onAnnotationValueChange?: (
    row: DatabaseRow,
    field: DatabaseFieldDefinition,
    value: unknown,
  ) => Promise<void> | void;
  /** What the server left out by design (a default window, a partial result). */
  notices?: string[];
  /** More rows follow the loaded ones (the server returned a `next_cursor`). */
  hasMore?: boolean;
  isLoadingMore?: boolean;
  /** Append the next page of the same view. */
  onLoadMore?: () => void;
}

const EMPTY_CONFIG: DatabaseViewConfig = {
  filters: {},
  sorts: [],
  grouping: {},
  display: {},
  layout: "table",
};
const EMPTY_GROUPS: DatabaseGroupSummary[] = [];
const EMPTY_EVIDENCE_BY_ROW_ID: Record<string, DatabaseRowEvidence | undefined> = {};
const EMPTY_FACETS: DatabaseFacets = {};
const EMPTY_COLLAPSED: ReadonlySet<string> = new Set();
const MIN_COLUMN_WIDTH = 96;
const DEFAULT_COLUMN_WIDTH = 180;
const ANNOTATION_VALUE_TYPES: DatabaseFieldValueType[] = [
  "text",
  "number",
  "bool",
  "datetime",
  "url",
  "json",
];

export function DatabaseViewTable({
  resourceFamilies,
  fieldCatalog,
  rows,
  savedViews,
  activeViewId,
  groups = EMPTY_GROUPS,
  facets = EMPTY_FACETS,
  total,
  isLoading = false,
  projectViewsAllowed = false,
  isEdited = false,
  hasOverride = false,
  evidenceByRowId = EMPTY_EVIDENCE_BY_ROW_ID,
  loadingEvidenceRowId,
  onViewChange,
  onConfigChange,
  onCreateView,
  onRenameView,
  onDuplicateView,
  onDeleteView,
  onResetOverride,
  onSaveEdits,
  onResetEdits,
  onCreateAnnotationField,
  onRowEvidenceLoad,
  onAnnotationValueChange,
  notices,
  hasMore = false,
  isLoadingMore = false,
  onLoadMore,
}: DatabaseViewTableProps) {
  const activeView = savedViews.find((view) => view.id === activeViewId) ?? savedViews[0] ?? null;
  const activeConfigKey = activeView?.id ?? "__empty__";
  const [draftConfig, setDraftConfig] = React.useState<{
    key: string;
    value: DatabaseViewConfig;
  } | null>(null);
  const config =
    draftConfig?.key === activeConfigKey ? draftConfig.value : configFromView(activeView);
  const [panel, setPanel] = React.useState<ToolbarPanel>(null);
  const [selectedRow, setSelectedRow] = React.useState<DatabaseRow | null>(null);
  // The builder owns a live working tree so in-progress groups (which would
  // collapse on serialize while they hold <2 leaves) survive across edits and
  // keep stable React keys. It is re-seeded from config when the view changes.
  const [filterDraft, setFilterDraft] = React.useState<{ key: string; tree: FilterGroup } | null>(
    null,
  );

  const visibleFieldSlugs = React.useMemo(
    () => inferVisibleFields(fieldCatalog, config.display),
    [fieldCatalog, config.display],
  );
  const visibleFields = React.useMemo(
    () => orderFields(fieldCatalog, visibleFieldSlugs, config.display),
    [fieldCatalog, visibleFieldSlugs, config.display],
  );
  // Use the live working tree while editing the active view; otherwise parse
  // the serialized config so saved/override filters render on first paint.
  // Memoize the parse so identical `config.filters` keeps stable node ids
  // (parseFilterTree mints fresh ids each call) — otherwise unrelated
  // re-renders would remount query-bar chips and flicker.
  const parsedFilterTree = React.useMemo(
    () => parseFilterTree(config.filters),
    [config.filters],
  );
  const filterTree =
    filterDraft?.key === activeConfigKey ? filterDraft.tree : parsedFilterTree;
  const filterCount = countFilterLeaves(filterTree);

  // Client-derived options from loaded rows — the fallback when the server
  // hasn't returned facets for a field yet (transient query / first paint).
  const derivedOptionsByField = React.useMemo(
    () => deriveFilterValueOptions(fieldCatalog, rows),
    [fieldCatalog, rows],
  );
  // Server facets win; map them into the value-option shape pickers consume.
  const facetOptionsByField = React.useMemo<FilterValueOptionsByField>(() => {
    const out: FilterValueOptionsByField = {};
    for (const slug of Object.keys(facets)) out[slug] = facetsToOptions(facets[slug]);
    return out;
  }, [facets]);
  const optionsFor = React.useCallback(
    (slug: string) => resolveValueOptions(slug, facetOptionsByField, derivedOptionsByField),
    [facetOptionsByField, derivedOptionsByField],
  );

  const groupableFields = React.useMemo(
    () => fieldCatalog.filter((field) => field.group_allowed),
    [fieldCatalog],
  );
  // The active group field. Board requires one, so fall back to the first
  // groupable field (e.g. status) when the layout is board but none is set.
  const explicitGroupField = config.grouping.field ? String(config.grouping.field) : "";
  const firstGroupableField = groupableFields[0]?.slug ?? "";
  const fallbackGroupField =
    config.layout === "board" && !explicitGroupField ? firstGroupableField : "";
  const groupField = explicitGroupField || fallbackGroupField;
  const groupFieldDef = React.useMemo(
    () => fieldCatalog.find((field) => field.slug === groupField),
    [fieldCatalog, groupField],
  );
  const hideEmptyGroups = config.display.hide_empty_groups ?? true;
  const rowGroups = React.useMemo<RowGroup[]>(
    () =>
      groupField
        ? partitionRowsIntoGroups(rows, groupField, groups, groupFieldDef, hideEmptyGroups)
        : [],
    [groupField, rows, groups, groupFieldDef, hideEmptyGroups],
  );

  // Collapsed group keys, owned here so they persist across re-renders. Keyed
  // by group value; switching the group field naturally re-seeds the set.
  const [collapsedByField, setCollapsedByField] = React.useState<Record<string, Set<string>>>({});
  const collapsedKeys = collapsedByField[groupField] ?? EMPTY_COLLAPSED;
  const toggleGroup = React.useCallback(
    (key: string) => {
      setCollapsedByField((current) => {
        const next = new Set(current[groupField] ?? []);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return { ...current, [groupField]: next };
      });
    },
    [groupField],
  );

  function setLayout(layout: DatabaseViewLayout) {
    if (layout === config.layout) return;
    // Switching to board with no explicit group seeds the first groupable
    // field so the choice persists; switching back to table leaves grouping
    // untouched. When nothing is groupable, board shows the choose-field prompt.
    if (layout === "board" && !explicitGroupField && firstGroupableField) {
      patchConfig({ layout, grouping: { field: firstGroupableField } });
      return;
    }
    patchConfig({ layout });
  }

  function commit(next: DatabaseViewConfig) {
    setDraftConfig({ key: activeConfigKey, value: next });
    onConfigChange?.(next);
  }

  function patchConfig(patch: Partial<DatabaseViewConfig>) {
    commit({ ...config, ...patch });
  }

  function toggleField(slug: string) {
    const nextVisible = visibleFieldSlugs.includes(slug)
      ? visibleFieldSlugs.filter((field) => field !== slug)
      : [...visibleFieldSlugs, slug];
    // Preserve the user's chosen ordering: keep the existing field_order entries
    // that are still visible, then append any newly enabled slugs at the end.
    const prevOrder = config.display.field_order?.length
      ? config.display.field_order
      : visibleFieldSlugs;
    const visibleSet = new Set(nextVisible);
    const keptOrder = prevOrder.filter((item) => visibleSet.has(item));
    const appended = nextVisible.filter((item) => !keptOrder.includes(item));
    patchConfig({
      display: {
        ...config.display,
        visible_fields: nextVisible,
        field_order: [...keptOrder, ...appended],
      },
    });
  }

  /** Persist a new visible-column order (drag/keyboard reorder in Properties). */
  function setFieldOrder(order: string[]) {
    patchConfig({
      display: {
        ...config.display,
        field_order: order,
      },
    });
  }

  /** Persist a single column's px width (header resize). */
  function setFieldWidth(slug: string, width: number) {
    const clamped = Math.max(MIN_COLUMN_WIDTH, Math.round(width));
    patchConfig({
      display: {
        ...config.display,
        field_widths: { ...(config.display.field_widths ?? {}), [slug]: clamped },
      },
    });
  }

  function setFilterTree(next: FilterGroup) {
    setFilterDraft({ key: activeConfigKey, tree: next });
    patchConfig({ filters: serializeFilterTree(next) });
  }

  function removeFilterChip(leafId: string) {
    setFilterTree(removeLeafById(filterTree, leafId));
  }

  function setSortRule(index: number, rule: DatabaseSortRule) {
    const next = [...config.sorts];
    next[index] = rule;
    patchConfig({ sorts: next });
  }

  function addSortRule(fieldSlug?: string) {
    const field =
      fieldCatalog.find((item) => item.slug === fieldSlug && item.sort_allowed) ??
      fieldCatalog.find((item) => item.sort_allowed);
    if (!field) return;
    patchConfig({ sorts: [...config.sorts, { field: field.slug, direction: "asc" }] });
  }

  function removeSortRule(index: number) {
    patchConfig({ sorts: config.sorts.filter((_, i) => i !== index) });
  }

  function openRow(row: DatabaseRow) {
    setSelectedRow(row);
    onRowEvidenceLoad?.(row);
  }

  function handleAnnotationValueChange(
    row: DatabaseRow,
    field: DatabaseFieldDefinition,
    value: unknown,
  ) {
    const result = onAnnotationValueChange?.(row, field, value);
    void Promise.resolve(result).then(() => {
      setSelectedRow((current) =>
        current?.id === row.id ? rowWithAnnotationValue(current, field, value) : current,
      );
    });
  }

  const personalViews = savedViews.filter((view) => view.scope === "personal");
  const projectViews = savedViews.filter((view) => view.scope === "project");
  const selectedEvidence = selectedRow ? evidenceByRowId[selectedRow.id] : undefined;

  return (
    <section
      className="flex min-h-[620px] flex-col overflow-hidden rounded-lg bg-background shadow-sm ring-1 ring-border/70"
      data-testid="database-view-table"
      data-resource-families={resourceFamilies.join(",")}
    >
      <div className="border-b bg-background">
        <div className="flex flex-col gap-2 px-3 py-2 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex min-w-0 items-center gap-2">
            <Rows3 className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <ViewTabs
              personalViews={personalViews}
              projectViews={projectViews}
              activeViewId={activeView?.id ?? null}
              projectViewsAllowed={projectViewsAllowed}
              hasOverride={hasOverride}
              onViewChange={onViewChange}
              onRenameView={onRenameView}
              onDuplicateView={onDuplicateView}
              onDeleteView={onDeleteView}
              onResetOverride={onResetOverride}
            />
            {isEdited && (
              <EditedIndicator onSave={onSaveEdits} onReset={onResetEdits} />
            )}
            <Badge variant="outline" className="hidden shrink-0 sm:inline-flex">
              <span className="text-2xs">{formatRowCount(total ?? rows.length)}</span>
            </Badge>
          </div>

          <div className="flex items-center gap-1 overflow-x-auto lg:justify-end">
            <LayoutSwitcher layout={config.layout} onChange={setLayout} />
            <span className="mx-0.5 hidden h-5 w-px shrink-0 bg-border sm:block" aria-hidden />
            <ToolbarPopoverButton
              active={panel === "filters"}
              count={filterCount}
              icon={<Filter />}
              label="Filters"
              onOpenChange={(open) => setPanel(open ? "filters" : null)}
            >
              <DatabaseFilterBuilder
                fields={fieldCatalog}
                root={filterTree}
                optionsFor={optionsFor}
                onChange={setFilterTree}
              />
            </ToolbarPopoverButton>
            <ToolbarPopoverButton
              active={panel === "sorts"}
              count={config.sorts.length}
              icon={<ListFilter />}
              label="Sort"
              onOpenChange={(open) => setPanel(open ? "sorts" : null)}
            >
              <SortPanel
                fields={fieldCatalog}
                sorts={config.sorts}
                onChange={setSortRule}
                onAdd={addSortRule}
                onRemove={removeSortRule}
              />
            </ToolbarPopoverButton>
            <ToolbarPopoverButton
              active={panel === "grouping"}
              count={config.grouping.field ? 1 : 0}
              icon={<Group />}
              label="Group"
              onOpenChange={(open) => setPanel(open ? "grouping" : null)}
            >
              <GroupingPanel
                fields={fieldCatalog}
                grouping={config.grouping}
                onChange={(grouping) => patchConfig({ grouping })}
              />
            </ToolbarPopoverButton>
            <ToolbarPopoverButton
              active={panel === "fields"}
              count={visibleFields.length}
              icon={<Columns3 />}
              label="Properties"
              onOpenChange={(open) => setPanel(open ? "fields" : null)}
            >
              <FieldPanel
                resourceFamilies={resourceFamilies}
                fields={fieldCatalog}
                visibleFields={visibleFields}
                visibleFieldSlugs={visibleFieldSlugs}
                onToggleField={toggleField}
                onReorderFields={setFieldOrder}
                projectAnnotationAllowed={Boolean(activeView?.project_id)}
                onCreateAnnotationField={onCreateAnnotationField}
              />
            </ToolbarPopoverButton>
            <ToolbarPopoverButton
              active={panel === "display"}
              icon={<SlidersHorizontal />}
              label="Display"
              onOpenChange={(open) => setPanel(open ? "display" : null)}
            >
              <DisplayPanel
                display={config.display}
                layout={config.layout}
                groupingActive={Boolean(groupField)}
                onChange={(display) => patchConfig({ display })}
                onLayoutChange={setLayout}
              />
            </ToolbarPopoverButton>
            <SaveViewMenu
              projectViewsAllowed={projectViewsAllowed}
              onCreateView={onCreateView}
            />
          </div>
        </div>

        <ActiveQueryBar
          chips={flattenFilterChips(filterTree)}
          sorts={config.sorts}
          grouping={config.grouping}
          fields={fieldCatalog}
          optionsFor={optionsFor}
          total={total ?? rows.length}
          visibleFieldCount={visibleFields.length}
          onRemoveChip={removeFilterChip}
          onOpenFilters={() => setPanel("filters")}
        />
      </div>

      {notices && notices.length > 0 ? (
        <ul className="shrink-0 space-y-0.5 text-xs text-muted-foreground" data-testid="database-notices">
          {notices.map((notice) => (
            <li key={notice}>{notice}</li>
          ))}
        </ul>
      ) : null}

      <DatabaseViewBody
        layout={config.layout}
        groupField={groupField}
        rows={rows}
        rowGroups={rowGroups}
        visibleFields={visibleFields}
        fieldWidths={config.display.field_widths}
        density={config.display.density ?? "compact"}
        isLoading={isLoading}
        collapsedKeys={collapsedKeys}
        onToggleGroup={toggleGroup}
        onResizeColumn={setFieldWidth}
        onOpenRow={openRow}
        onOpenGrouping={() => setPanel("grouping")}
      />

      {hasMore && onLoadMore ? (
        <div
          className="flex shrink-0 items-center justify-center gap-3 py-2 text-xs text-muted-foreground"
          data-testid="database-load-more"
        >
          <span className="tabular-nums">
            {rows.length.toLocaleString()} of {formatRowCount(total ?? rows.length)}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onLoadMore}
            disabled={isLoadingMore}
          >
            {isLoadingMore ? "Loading…" : "Load more"}
          </Button>
        </div>
      ) : null}

      <RowDetailDrawer
        row={selectedRow}
        fields={fieldCatalog}
        visibleFields={visibleFields}
        evidence={selectedEvidence}
        loading={Boolean(selectedRow) && loadingEvidenceRowId === selectedRow?.id}
        onAnnotationValueChange={handleAnnotationValueChange}
        onClose={() => setSelectedRow(null)}
      />
    </section>
  );
}

/** Picks the results surface: board, grouped table, or flat table. */
function DatabaseViewBody({
  layout,
  groupField,
  rows,
  rowGroups,
  visibleFields,
  fieldWidths,
  density,
  isLoading,
  collapsedKeys,
  onToggleGroup,
  onResizeColumn,
  onOpenRow,
  onOpenGrouping,
}: {
  layout: DatabaseViewLayout;
  groupField: string;
  rows: DatabaseRow[];
  rowGroups: RowGroup[];
  visibleFields: DatabaseFieldDefinition[];
  fieldWidths?: Record<string, number>;
  density: "compact" | "comfortable";
  isLoading: boolean;
  collapsedKeys: ReadonlySet<string>;
  onToggleGroup: (key: string) => void;
  onResizeColumn: (slug: string, width: number) => void;
  onOpenRow: (row: DatabaseRow) => void;
  onOpenGrouping: () => void;
}) {
  if (layout === "board") {
    return groupField ? (
      <DatabaseBoard
        groups={rowGroups}
        groupField={groupField}
        visibleFields={visibleFields}
        onOpenRow={onOpenRow}
      />
    ) : (
      <GroupPrompt onOpenGrouping={onOpenGrouping} />
    );
  }
  if (groupField) {
    return (
      <GroupedGrid
        groups={rowGroups}
        visibleFields={visibleFields}
        density={density}
        collapsedKeys={collapsedKeys}
        onToggleGroup={onToggleGroup}
        onOpenRow={onOpenRow}
      />
    );
  }
  return (
    <DatabaseGrid
      rows={rows}
      visibleFields={visibleFields}
      fieldWidths={fieldWidths}
      density={density}
      isLoading={isLoading}
      onResizeColumn={onResizeColumn}
      onOpenRow={onOpenRow}
    />
  );
}

function DatabaseGrid({
  rows,
  visibleFields,
  fieldWidths,
  density,
  isLoading,
  onResizeColumn,
  onOpenRow,
}: {
  rows: DatabaseRow[];
  visibleFields: DatabaseFieldDefinition[];
  fieldWidths?: Record<string, number>;
  density: "compact" | "comfortable";
  isLoading: boolean;
  onResizeColumn: (slug: string, width: number) => void;
  onOpenRow: (row: DatabaseRow) => void;
}) {
  const widthFor = (slug: string) => fieldWidths?.[slug] ?? DEFAULT_COLUMN_WIDTH;
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <Table className="table-fixed">
        {/* Explicit colgroup so stored widths drive layout without per-cell style. */}
        <colgroup>
          {visibleFields.map((field) => (
            <col
              key={field.slug}
              className="w-var"
              style={{ "--size": `${widthFor(field.slug)}px` } as React.CSSProperties}
            />
          ))}
          <col className="w-var" style={{ "--size": "44px" } as React.CSSProperties} />
        </colgroup>
        <thead
          data-slot="table-header"
          className="sticky top-0 z-10 bg-background shadow-border-line [&_tr]:border-b"
        >
          <tr>
            {visibleFields.map((field) => (
              <ColumnHeaderCell
                key={field.slug}
                field={field}
                width={widthFor(field.slug)}
                onResize={(width) => onResizeColumn(field.slug, width)}
              />
            ))}
            <TableHead className="w-11" aria-label="Details" />
          </tr>
        </thead>
        <TableBody>
          {isLoading ? (
            <SkeletonRows columns={visibleFields.length + 1} />
          ) : rows.length === 0 ? (
            <TableRow>
              <TableCell
                colSpan={visibleFields.length + 1}
                className="h-32 text-center text-sm"
              >
                <span className="text-muted-foreground">No rows</span>
              </TableCell>
            </TableRow>
          ) : (
            rows.map((row) => (
              <TableRow
                key={row.id}
                className="group/row cursor-pointer"
                data-testid="database-row"
                onClick={() => onOpenRow(row)}
              >
                {visibleFields.map((field) => (
                  <TableCell
                    key={`${row.id}:${field.slug}`}
                    className={cn(
                      "truncate px-3 text-xs",
                      density === "compact" ? "py-2" : "py-3",
                    )}
                    title={formatFieldValue(field, row.values[field.slug])}
                  >
                    <CellValue field={field} value={row.values[field.slug]} />
                  </TableCell>
                ))}
                <TableCell className="w-11 px-2">
                  <span className="inline-flex opacity-100 md:opacity-0 md:group-hover/row:opacity-100 md:group-focus-within/row:opacity-100">
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label="Open row detail"
                      onClick={(event) => {
                        event.stopPropagation();
                        onOpenRow(row);
                      }}
                    >
                      <PanelRightOpen className="size-4" />
                    </Button>
                  </span>
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </div>
  );
}

/**
 * A flat-table header cell with a right-edge resize handle. Dragging the handle
 * resizes the column live (pointer capture survives leaving the handle); a
 * double-click resets to the default width. Keyboard users can resize via
 * ArrowLeft/ArrowRight on the focusable handle (8px steps, 32px with Shift).
 */
function ColumnHeaderCell({
  field,
  width,
  onResize,
}: {
  field: DatabaseFieldDefinition;
  width: number;
  onResize: (width: number) => void;
}) {
  const startRef = React.useRef<{ x: number; width: number } | null>(null);

  function onPointerDown(event: React.PointerEvent<HTMLButtonElement>) {
    event.preventDefault();
    event.stopPropagation();
    startRef.current = { x: event.clientX, width };
    event.currentTarget.setPointerCapture(event.pointerId);
  }
  function onPointerMove(event: React.PointerEvent<HTMLButtonElement>) {
    const start = startRef.current;
    if (!start) return;
    onResize(start.width + (event.clientX - start.x));
  }
  function onPointerUp(event: React.PointerEvent<HTMLButtonElement>) {
    startRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }
  function onKeyDown(event: React.KeyboardEvent<HTMLButtonElement>) {
    const step = event.shiftKey ? 32 : 8;
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      onResize(width - step);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      onResize(width + step);
    }
  }

  return (
    <TableHead
      className="group/col relative h-9 truncate px-3 text-2xs font-medium uppercase"
      title={field.label}
    >
      <span className="inline-flex min-w-0 items-center gap-1">
        <span className="truncate">{field.label}</span>
        {field.edit_policy === "annotation" && (
          <Badge variant="outline" size="tight">
            <span className="text-3xs">A</span>
          </Badge>
        )}
      </span>
      <button
        type="button"
        aria-label={`Resize ${field.label} column`}
        data-testid="database-column-resize"
        className={cn(
          "absolute inset-y-0 right-0 z-10 flex w-2 cursor-col-resize touch-none items-center justify-center",
          "outline-none focus-visible:ring-ring/50 focus-visible:ring-3px",
        )}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onDoubleClick={() => onResize(DEFAULT_COLUMN_WIDTH)}
        onKeyDown={onKeyDown}
        onClick={(event) => event.stopPropagation()}
      >
        <span className="h-4 w-px bg-border opacity-0 transition-opacity group-hover/col:opacity-100" />
      </button>
    </TableHead>
  );
}

function ViewTabs({
  personalViews,
  projectViews,
  activeViewId,
  projectViewsAllowed,
  hasOverride,
  onViewChange,
  onRenameView,
  onDuplicateView,
  onDeleteView,
  onResetOverride,
}: {
  personalViews: DatabaseSavedView[];
  projectViews: DatabaseSavedView[];
  activeViewId: string | null;
  projectViewsAllowed: boolean;
  hasOverride: boolean;
  onViewChange?: (viewId: string) => void;
  onRenameView?: (view: DatabaseSavedView, name: string) => void;
  onDuplicateView?: (view: DatabaseSavedView) => void;
  onDeleteView?: (view: DatabaseSavedView) => void;
  onResetOverride?: (view: DatabaseSavedView) => void;
}) {
  const views = [...personalViews, ...projectViews];
  // Transient (unsaved) tabs aren't real saved views — they have no management
  // surface and gate the menu off so we don't offer rename/delete on a stub.
  const hasManagement = Boolean(
    onRenameView || onDuplicateView || onDeleteView || onResetOverride,
  );
  return (
    <div
      className="flex min-w-0 items-center gap-1 overflow-x-auto"
      role="tablist"
      aria-label="Saved views"
    >
      {views.map((view) => {
        const active = view.id === activeViewId;
        const isReal = view.id !== "__transient__" && view.id !== "__empty__";
        // Project-shared views require editor rights to rename/delete; personal
        // views are always editable by their owner. The backend enforces the
        // real boundary — this keeps the surface honest.
        const canEdit = view.scope === "project" ? projectViewsAllowed : true;
        return (
          <div
            key={view.id}
            className={cn(
              "inline-flex h-8 min-w-0 shrink-0 items-center gap-1 rounded-md pl-2.5 text-sm font-medium transition-ink-lift",
              active
                ? "bg-muted text-foreground shadow-inset-border"
                : "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
              active && isReal && hasManagement ? "pr-1" : "pr-2.5",
            )}
          >
            <button
              type="button"
              role="tab"
              aria-selected={active}
              className="inline-flex min-w-0 items-center gap-1.5 outline-none focus-visible:ring-ring/50 focus-visible:ring-3px rounded-sm"
              onClick={() => onViewChange?.(view.id)}
            >
              <span className="max-w-[160px] truncate">{view.name}</span>
              {view.scope === "project" && (
                <Badge variant="outline" size="tight" className="hidden sm:inline-flex">
                  <span className="text-3xs">Shared</span>
                </Badge>
              )}
            </button>
            {active && isReal && hasManagement && (
              <ViewTabMenu
                view={view}
                canEdit={canEdit}
                hasOverride={view.scope === "project" && hasOverride}
                onRename={onRenameView}
                onDuplicate={onDuplicateView}
                onDelete={onDeleteView}
                onResetOverride={onResetOverride}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}

/**
 * Quiet "Edited" affordance shown on the toolbar when the active view's working
 * config drifts from its persisted baseline. The dot reads as unsaved state
 * (Linear/Notion convention); Save persists and Reset discards. We surface the
 * existing auto-persist-as-override behavior here instead of hiding it.
 */
function EditedIndicator({
  onSave,
  onReset,
}: {
  onSave?: () => void;
  onReset?: () => void;
}) {
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1 rounded-md border border-surface-warning-border bg-surface-warning pl-2 pr-1 text-2xs font-medium text-surface-warning-foreground"
      data-testid="database-view-edited"
    >
      <span className="size-1.5 rounded-full bg-surface-warning-foreground" aria-hidden />
      <span className="hidden sm:inline">Edited</span>
      {onSave && (
        <Button
          variant="ghost"
          size="xs"
          aria-label="Save view edits"
          data-testid="database-view-save-edits"
          className="group/save relative h-5"
          onClick={onSave}
        >
          <span
            aria-hidden
            className="absolute inset-0 rounded-md bg-surface-warning-foreground/10 opacity-0 group-hover/save:opacity-100"
          />
          <span className="relative -mx-1.5 inline-flex items-center gap-1 text-2xs text-surface-warning-foreground">
            <Save className="size-3" />
            Save
          </span>
        </Button>
      )}
      {onReset && (
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="Discard view edits"
          data-testid="database-view-reset-edits"
          className="group/reset relative size-5"
          onClick={onReset}
        >
          <span
            aria-hidden
            className="absolute inset-0 rounded-md bg-surface-warning-foreground/10 opacity-0 group-hover/reset:opacity-100"
          />
          <RotateCcw className="relative size-3 text-surface-warning-foreground" />
        </Button>
      )}
    </span>
  );
}

function ToolbarPopoverButton({
  active,
  count,
  icon,
  label,
  onOpenChange,
  children,
}: {
  active: boolean;
  count?: number;
  icon: React.ReactNode;
  label: string;
  onOpenChange: (open: boolean) => void;
  children: React.ReactNode;
}) {
  return (
    <Popover open={active} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <Button
          variant={active ? "secondary" : "ghost"}
          size="sm"
          aria-pressed={active}
          aria-label={label}
        >
          <span className="-mx-1.5 inline-flex items-center gap-1 text-xs">
            {icon}
            <span className="hidden md:inline">{label}</span>
            {count ? (
              <span className="ml-0.5 feel-tabular text-muted-foreground">{count}</span>
            ) : null}
          </span>
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="max-h-[min(620px,calc(100vh-7rem))] w-[min(720px,calc(100vw-1.5rem))] overflow-auto p-0"
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}

function SaveViewMenu({
  projectViewsAllowed,
  onCreateView,
}: {
  projectViewsAllowed: boolean;
  onCreateView?: (scope: DatabaseViewScope) => void;
}) {
  const [open, setOpen] = React.useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" aria-label="Save view">
          <Save className="size-4" />
          <span className="hidden text-xs sm:inline">Save</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-52 p-1">
        <div className="px-2 py-1.5 text-xs font-medium text-muted-foreground">Save as</div>
        <button
          type="button"
          className="flex min-h-9 w-full items-center rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
          data-testid="database-create-personal-view"
          onClick={() => {
            onCreateView?.("personal");
            setOpen(false);
          }}
        >
          Personal view
        </button>
        <button
          type="button"
          className="flex min-h-9 w-full items-center rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px disabled:pointer-events-none disabled:opacity-50"
          data-testid="database-create-project-view"
          disabled={!projectViewsAllowed}
          onClick={() => {
            onCreateView?.("project");
            setOpen(false);
          }}
        >
          Project shared view
        </button>
      </PopoverContent>
    </Popover>
  );
}

function ActiveQueryBar({
  chips,
  sorts,
  grouping,
  fields,
  optionsFor,
  total,
  visibleFieldCount,
  onRemoveChip,
  onOpenFilters,
}: {
  chips: FilterChip[];
  sorts: DatabaseSortRule[];
  grouping: Record<string, unknown>;
  fields: DatabaseFieldDefinition[];
  optionsFor: (slug: string) => FilterValueOption[];
  total: number;
  visibleFieldCount: number;
  onRemoveChip: (leafId: string) => void;
  onOpenFilters: () => void;
}) {
  const hasRules = chips.length > 0 || sorts.length > 0 || Boolean(grouping.field);
  return (
    <div className="flex min-h-9 items-center gap-2 overflow-x-auto border-t bg-muted/20 px-3 py-1.5 text-xs">
      <span className="shrink-0 tabular-nums text-muted-foreground">
        {formatRowCount(total)}
      </span>
      <span className="shrink-0 text-muted-foreground">·</span>
      <span className="shrink-0 tabular-nums text-muted-foreground">
        {visibleFieldCount} properties
      </span>
      {hasRules ? <span className="shrink-0 text-muted-foreground">·</span> : null}
      {chips.map((chip) => (
        <RuleChip
          key={chip.leaf.id}
          prefix={chip.inOrGroup ? "Any of" : undefined}
          label={formatChipLabel(chip, fields, optionsFor)}
          onClick={onOpenFilters}
          onRemove={() => onRemoveChip(chip.leaf.id)}
        />
      ))}
      {sorts.map((sort, index) => (
        <RuleChip
          key={`${sort.field}:${sort.direction}:${index}`}
          label={formatSortRule(sort, fields)}
          muted
        />
      ))}
      {grouping.field ? (
        <RuleChip label={`Grouped by ${fieldLabel(fields, String(grouping.field))}`} muted />
      ) : null}
    </div>
  );
}

function RuleChip({
  label,
  prefix,
  muted,
  onClick,
  onRemove,
}: {
  label: string;
  prefix?: string;
  muted?: boolean;
  onClick?: () => void;
  onRemove?: () => void;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-6 shrink-0 items-center overflow-hidden rounded-md border bg-background text-xs",
        muted && "bg-muted/40 text-muted-foreground",
      )}
    >
      {prefix && (
        <span className="flex h-full items-center border-r bg-muted/50 px-1.5 font-medium text-muted-foreground">
          {prefix}
        </span>
      )}
      <button
        type="button"
        className="h-full max-w-[280px] truncate px-2 outline-none focus-visible:ring-ring/50 focus-visible:ring-3px"
        onClick={onClick}
        disabled={!onClick}
      >
        {label}
      </button>
      {onRemove && (
        <button
          type="button"
          className="flex h-full w-6 items-center justify-center border-l text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-ring/50 focus-visible:ring-3px"
          aria-label={`Remove ${label}`}
          onClick={onRemove}
        >
          <X className="size-3" />
        </button>
      )}
    </span>
  );
}

function FieldPanel({
  resourceFamilies,
  fields,
  visibleFields,
  visibleFieldSlugs,
  projectAnnotationAllowed,
  onToggleField,
  onReorderFields,
  onCreateAnnotationField,
}: {
  resourceFamilies: DatabaseResourceFamily[];
  fields: DatabaseFieldDefinition[];
  /** Visible fields in display order (drives the reorder list). */
  visibleFields: DatabaseFieldDefinition[];
  visibleFieldSlugs: string[];
  projectAnnotationAllowed: boolean;
  onToggleField: (slug: string) => void;
  onReorderFields: (order: string[]) => void;
  onCreateAnnotationField?: (field: DatabaseAnnotationFieldDraft) => Promise<void> | void;
}) {
  const [query, setQuery] = React.useState("");
  const [draft, setDraft] = React.useState<DatabaseAnnotationFieldDraft>({
    scope: "personal",
    resource_family: resourceFamilies[0] ?? "code_session",
    label: "",
    value_type: "text",
  });
  const [creating, setCreating] = React.useState(false);
  const canSubmit = draft.label.trim().length > 0 && Boolean(onCreateAnnotationField);
  const filteredFields = filterFieldsByQuery(fields, query);
  const fieldGroups = groupFieldsByResource(filteredFields);

  async function createField() {
    if (!canSubmit) return;
    setCreating(true);
    try {
      await onCreateAnnotationField?.({
        ...draft,
        scope: draft.scope === "project" && projectAnnotationAllowed ? "project" : "personal",
        label: draft.label.trim(),
      });
      setDraft((current) => ({ ...current, label: "" }));
    } finally {
      setCreating(false);
    }
  }

  return (
    <div className="p-2">
      <PanelHeader title="Properties" count={visibleFieldSlugs.length} />

      {visibleFields.length > 0 && (
        <div className="mt-2">
          <p className="px-1 pb-1 text-2xs font-medium uppercase text-muted-foreground">
            Shown · drag to reorder
          </p>
          <div className="max-h-44 overflow-auto rounded-md border p-1">
            <ColumnReorderList
              fields={visibleFields}
              onReorder={onReorderFields}
              onRemove={onToggleField}
            />
          </div>
        </div>
      )}

      <label className="relative mt-3 flex h-9 w-full min-w-0 cursor-text items-center border border-border-default bg-bg-field-area pl-5 transition-colors has-[:focus-visible]:ring-1 has-[:focus-visible]:ring-button-border-focus">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          variant="unstyled"
          className="h-full min-w-0 flex-1"
          aria-label="Find property"
          value={query}
          placeholder="Find property"
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>

      <div className="mt-2 max-h-72 overflow-auto rounded-md border">
        {fieldGroups.map(([resource, groupFields]) => (
          <div key={resource}>
            <div className="sticky top-0 z-10 border-b bg-muted px-2 py-1 text-2xs font-medium uppercase text-muted-foreground">
              {formatResourceFamilyLabel(resource)}
            </div>
            {groupFields.map((field) => (
              <label
                key={field.slug}
                className="flex min-h-10 cursor-pointer items-center gap-2 border-b px-2 py-1.5 text-sm last:border-b-0 hover:bg-muted/50"
              >
                <input
                  type="checkbox"
                  className="size-4"
                  checked={visibleFieldSlugs.includes(field.slug)}
                  onChange={() => onToggleField(field.slug)}
                />
                <span className="min-w-0 flex-1 truncate">{field.label}</span>
                <span className="shrink-0 text-2xs text-muted-foreground">
                  {formatValueType(field.value_type)}
                </span>
                {field.edit_policy === "annotation" && (
                  <Badge variant="outline" size="tight">
                    <span className="text-3xs">A</span>
                  </Badge>
                )}
              </label>
            ))}
          </div>
        ))}
      </div>

      {onCreateAnnotationField && (
        <div className="mt-3 rounded-md border bg-muted/20 p-2">
          <div className="grid gap-2 md:grid-cols-[minmax(160px,1fr)_120px_140px_120px_auto]">
            <div className="min-w-0">
              <Input
                size="sm"
                aria-label="Annotation field label"
                value={draft.label}
                placeholder="New annotation"
                spellCheck={false}
                autoComplete="off"
                onChange={(event) =>
                  setDraft((current) => ({ ...current, label: event.target.value }))
                }
              />
            </div>
            <select
              className="h-8 rounded-md border bg-background px-2 text-sm"
              aria-label="Annotation field type"
              value={draft.value_type}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  value_type: event.target.value as DatabaseFieldValueType,
                }))
              }
            >
              {ANNOTATION_VALUE_TYPES.map((type) => (
                <option key={type} value={type}>
                  {formatValueType(type)}
                </option>
              ))}
            </select>
            <select
              className="h-8 rounded-md border bg-background px-2 text-sm"
              aria-label="Annotation resource"
              value={draft.resource_family}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  resource_family: event.target.value as DatabaseResourceFamily,
                }))
              }
            >
              {resourceFamilies.map((family) => (
                <option key={family} value={family}>
                  {formatResourceFamilyLabel(family)}
                </option>
              ))}
            </select>
            <select
              className="h-8 rounded-md border bg-background px-2 text-sm"
              aria-label="Annotation scope"
              value={draft.scope}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  scope: event.target.value as DatabaseViewScope,
                }))
              }
            >
              <option value="personal">Personal</option>
              <option value="project" disabled={!projectAnnotationAllowed}>
                Project
              </option>
            </select>
            <Button
              variant="outline"
              size="sm"
              aria-label="Add annotation field"
              onClick={createField}
              disabled={!canSubmit || creating}
            >
              <Type className="size-4" />
              Field
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function SortPanel({
  fields,
  sorts,
  onChange,
  onAdd,
  onRemove,
}: {
  fields: DatabaseFieldDefinition[];
  sorts: DatabaseSortRule[];
  onChange: (index: number, sort: DatabaseSortRule) => void;
  onAdd: (fieldSlug?: string) => void;
  onRemove: (index: number) => void;
}) {
  const [query, setQuery] = React.useState("");
  const sortableFields = fields.filter((field) => field.sort_allowed);
  const matchingFields = filterFieldsByQuery(sortableFields, query).slice(0, 12);
  return (
    <div className="p-2">
      <PanelHeader title="Sort" count={sorts.length} />
      <div className="mt-2 space-y-2">
        {sorts.map((sort, index) => (
          <div
            key={`${sort.field}:${index}`}
            className="grid gap-2 rounded-md border bg-muted/20 p-2 sm:grid-cols-[minmax(0,1fr)_120px_32px]"
          >
            <FieldPickerButton
              fields={sortableFields}
              value={sort.field}
              ariaLabel="Sort field"
              onChange={(field) => onChange(index, { ...sort, field })}
            />
            <DirectionButton
              direction={sort.direction}
              onChange={(direction) => onChange(index, { ...sort, direction })}
            />
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Remove sort"
              onClick={() => onRemove(index)}
            >
              <X className="size-4" />
            </Button>
          </div>
        ))}
      </div>
      <div className="mt-3 border-t pt-2">
        <label className="relative flex h-9 w-full min-w-0 cursor-text items-center border border-border-default bg-bg-field-area pl-5 transition-colors has-[:focus-visible]:ring-1 has-[:focus-visible]:ring-button-border-focus">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            variant="unstyled"
            className="h-full min-w-0 flex-1"
            aria-label="Find sort property"
            value={query}
            placeholder="Sort by property"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="mt-2 grid max-h-48 gap-1 overflow-auto sm:grid-cols-2">
          {matchingFields.map((field) => (
            <button
              type="button"
              key={field.slug}
              aria-label={`Add sort ${field.label}`}
              className="flex min-h-10 items-center justify-between gap-3 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
              onClick={() => onAdd(field.slug)}
            >
              <span className="truncate">{field.label}</span>
              <Plus className="size-3.5 text-muted-foreground" />
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function GroupingPanel({
  fields,
  grouping,
  onChange,
}: {
  fields: DatabaseFieldDefinition[];
  grouping: Record<string, unknown>;
  onChange: (grouping: Record<string, unknown>) => void;
}) {
  const groupableFields = fields.filter((field) => field.group_allowed);
  return (
    <div className="p-2">
      <PanelHeader title="Group" count={grouping.field ? 1 : 0} />
      <div className="mt-2 grid gap-2">
        <FieldPickerButton
          fields={groupableFields}
          value={String(grouping.field ?? "")}
          emptyLabel="No grouping"
          ariaLabel="Group field"
          onChange={(field) => onChange(field ? { field } : {})}
        />
        <Button variant="ghost" size="sm" onClick={() => onChange({})}>
          Clear grouping
        </Button>
      </div>
    </div>
  );
}

function DisplayPanel({
  display,
  layout,
  groupingActive,
  onChange,
  onLayoutChange,
}: {
  display: DatabaseViewDisplayConfig;
  layout: DatabaseViewLayout;
  groupingActive: boolean;
  onChange: (display: DatabaseViewDisplayConfig) => void;
  onLayoutChange: (layout: DatabaseViewLayout) => void;
}) {
  const density = display.density ?? "compact";
  const hideEmpty = display.hide_empty_groups ?? true;
  return (
    <div className="p-2">
      <PanelHeader title="Display" />

      <p className="mt-2 text-2xs font-medium uppercase text-muted-foreground">Layout</p>
      <div className="mt-1 grid grid-cols-2 gap-2">
        <SegmentToggle
          label="Table"
          icon={<Table2 className="size-4" />}
          active={layout === "table"}
          onClick={() => onLayoutChange("table")}
        />
        <SegmentToggle
          label="Board"
          icon={<LayoutGrid className="size-4" />}
          active={layout === "board"}
          onClick={() => onLayoutChange("board")}
        />
      </div>

      <p className="mt-3 text-2xs font-medium uppercase text-muted-foreground">Density</p>
      <div className="mt-1 grid grid-cols-2 gap-2">
        <SegmentToggle
          label="Compact"
          active={density === "compact"}
          onClick={() => onChange({ ...display, density: "compact" })}
        />
        <SegmentToggle
          label="Comfortable"
          active={density === "comfortable"}
          onClick={() => onChange({ ...display, density: "comfortable" })}
        />
      </div>

      {groupingActive && (
        <label className="mt-3 flex min-h-10 cursor-pointer items-center justify-between gap-2 rounded-md border px-2.5 text-sm hover:bg-muted/50">
          <span>Hide empty groups</span>
          <input
            type="checkbox"
            className="size-4"
            aria-label="Hide empty groups"
            checked={hideEmpty}
            onChange={(event) =>
              onChange({ ...display, hide_empty_groups: event.target.checked })
            }
          />
        </label>
      )}
    </div>
  );
}

function SegmentToggle({
  label,
  icon,
  active,
  onClick,
}: {
  label: string;
  icon?: React.ReactNode;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      className={cn(
        "flex h-10 items-center justify-center gap-1.5 rounded-md border text-sm font-medium outline-none",
        "transition-colors focus-visible:ring-ring/50 focus-visible:ring-3px",
        active ? "bg-muted" : "hover:bg-muted/70",
      )}
      onClick={onClick}
    >
      {icon}
      {label}
    </button>
  );
}

/** Compact table|board segmented control for the toolbar. */
function LayoutSwitcher({
  layout,
  onChange,
}: {
  layout: DatabaseViewLayout;
  onChange: (layout: DatabaseViewLayout) => void;
}) {
  return (
    <div
      role="group"
      aria-label="Layout"
      className="flex shrink-0 items-center rounded-md border bg-background p-0.5"
    >
      <LayoutSwitcherButton
        label="Table layout"
        active={layout === "table"}
        icon={<Table2 className="size-4" />}
        onClick={() => onChange("table")}
      />
      <LayoutSwitcherButton
        label="Board layout"
        active={layout === "board"}
        icon={<LayoutGrid className="size-4" />}
        onClick={() => onChange("board")}
      />
    </div>
  );
}

function LayoutSwitcherButton({
  label,
  active,
  icon,
  onClick,
}: {
  label: string;
  active: boolean;
  icon: React.ReactNode;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={active}
      className={cn(
        "flex size-7 items-center justify-center rounded-5px outline-none",
        "transition-colors focus-visible:ring-ring/50 focus-visible:ring-3px",
        active
          ? "bg-muted text-foreground shadow-inset-border"
          : "text-muted-foreground hover:text-foreground",
      )}
      onClick={onClick}
    >
      {icon}
    </button>
  );
}

/** Quiet board empty-state when no group field is chosen. */
function GroupPrompt({ onOpenGrouping }: { onOpenGrouping: () => void }) {
  return (
    <div
      className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 p-8 text-center"
      data-testid="database-board-prompt"
    >
      <LayoutGrid className="size-7 text-muted-foreground" aria-hidden />
      <div className="space-y-1">
        <p className="text-sm font-medium">Choose a field to group by</p>
        <p className="text-xs text-muted-foreground">
          The board organizes rows into columns by a grouping field.
        </p>
      </div>
      <Button variant="outline" size="sm" onClick={onOpenGrouping}>
        <Group className="size-4" />
        Set grouping
      </Button>
    </div>
  );
}

function PanelHeader({
  title,
  count,
  action,
}: {
  title: string;
  count?: number;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex h-8 items-center justify-between gap-2">
      <div className="flex min-w-0 items-center gap-2">
        <span className="truncate text-sm font-medium">{title}</span>
        {typeof count === "number" && (
          <Badge variant="outline" className="feel-tabular">
            <span className="-mx-0.5 text-3xs">{count}</span>
          </Badge>
        )}
      </div>
      {action}
    </div>
  );
}

function DirectionButton({
  direction,
  onChange,
}: {
  direction: "asc" | "desc";
  onChange: (direction: "asc" | "desc") => void;
}) {
  const Icon = direction === "asc" ? ArrowDownAZ : ArrowDownZA;
  return (
    <Button
      variant="outline"
      size="sm"
      aria-label="Sort direction"
      className="justify-start"
      onClick={() => onChange(direction === "asc" ? "desc" : "asc")}
    >
      <Icon className="size-4" />
      <span className="text-sm">{direction === "asc" ? "Asc" : "Desc"}</span>
    </Button>
  );
}

function SkeletonRows({ columns }: { columns: number }) {
  return (
    <>
      {Array.from({ length: 8 }).map((_, rowIndex) => (
        <TableRow key={rowIndex}>
          {Array.from({ length: columns }).map((__, colIndex) => (
            <TableCell key={colIndex}>
              <div className="h-4 animate-pulse rounded bg-muted" />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  );
}

/**
 * Accessible, animated row-detail drawer. Reuses the shadcn `Sheet` (radix
 * Dialog) primitive, which supplies the focus trap, Escape-to-close,
 * scroll-lock, `role="dialog"` + `aria-modal`, backdrop click-to-close, and the
 * slide-in/out animation for free. The top section keeps the field rows + inline
 * annotation editing; the evidence region below renders the designed
 * {@link RowEvidence} surface instead of a raw JSON dump.
 */
function RowDetailDrawer({
  row,
  fields,
  visibleFields,
  evidence,
  loading,
  onAnnotationValueChange,
  onClose,
}: {
  row: DatabaseRow | null;
  fields: DatabaseFieldDefinition[];
  visibleFields: DatabaseFieldDefinition[];
  evidence: DatabaseRowEvidence | undefined;
  loading: boolean;
  onAnnotationValueChange?: (
    row: DatabaseRow,
    field: DatabaseFieldDefinition,
    value: unknown,
  ) => Promise<void> | void;
  onClose: () => void;
}) {
  const open = Boolean(row);
  // Keep the last row + evidence so the drawer retains its content while the
  // Sheet plays its exit animation, instead of flashing an empty panel for
  // ~300ms when `row` is nulled on close. Held in state (not a render-time ref)
  // to satisfy the lint rule against accessing refs during render; `row` is
  // used directly while open so there's no one-frame flash on open either.
  const [retained, setRetained] = React.useState<{
    row: DatabaseRow;
    evidence: DatabaseRowEvidence | undefined;
  } | null>(null);
  React.useEffect(() => {
    if (row) setRetained({ row, evidence });
  }, [row, evidence]);
  const displayRow = row ?? retained?.row ?? null;
  const displayEvidence = row ? evidence : retained?.evidence;
  const visible = visibleFields.length > 0 ? visibleFields : fields.slice(0, 8);
  return (
    <Sheet open={open} onOpenChange={(next) => (next ? undefined : onClose())}>
      <SheetContent
        side="right"
        showCloseButton={false}
        className="w-full gap-0 p-0 sm:max-w-xl"
        aria-label="Row detail"
      >
        {displayRow ? (
          <>
            <SheetHeader className="flex flex-row items-start justify-between gap-3 space-y-0 border-b px-4 py-3">
              <div className="min-w-0">
                <SheetTitle className="truncate text-sm">
                  {formatValue(displayRow.values.name_or_id)}
                </SheetTitle>
                <SheetDescription className="text-xs">
                  {formatResourceFamilyLabel(displayRow.resource_family)}
                </SheetDescription>
              </div>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Close row detail"
                onClick={onClose}
              >
                <X className="size-4" />
              </Button>
            </SheetHeader>
            <div
              className="min-h-0 flex-1 space-y-4 overflow-auto p-4"
              data-testid="database-row-drawer"
            >
              <div className="grid gap-2">
                {visible.map((field) => (
                  <div
                    key={field.slug}
                    className="grid grid-cols-[140px_minmax(0,1fr)] gap-3 text-xs"
                  >
                    <span className="truncate text-muted-foreground">{field.label}</span>
                    {field.edit_policy === "annotation" ? (
                      <AnnotationValueEditor
                        key={`${displayRow.id}:${field.slug}:${formatEditableValue(displayRow.values[field.slug])}`}
                        field={field}
                        value={displayRow.values[field.slug]}
                        onChange={(value) => onAnnotationValueChange?.(displayRow, field, value)}
                      />
                    ) : (
                      <span className="min-w-0 break-words">
                        {formatFieldValue(field, displayRow.values[field.slug])}
                      </span>
                    )}
                  </div>
                ))}
              </div>
              <div className="border-t pt-4">
                <RowEvidence evidence={displayEvidence} loading={loading} />
              </div>
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

function AnnotationValueEditor({
  field,
  value,
  onChange,
}: {
  field: DatabaseFieldDefinition;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  function commit(nextDraft: string) {
    const nextValue = parseEditableValue(field, nextDraft);
    if (JSON.stringify(nextValue) === JSON.stringify(value ?? "")) return;
    onChange(nextValue);
  }

  if (field.value_type === "bool") {
    return (
      <input
        type="checkbox"
        aria-label={`Edit ${field.label}`}
        checked={Boolean(value)}
        onChange={(event) => onChange(event.target.checked)}
      />
    );
  }

  return (
    <Input
      size="sm"
      className="min-w-0"
      type={inputTypeForField(field)}
      aria-label={`Edit ${field.label}`}
      defaultValue={formatEditableValue(value)}
      onBlur={(event) => commit(event.currentTarget.value)}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.currentTarget.blur();
        }
      }}
    />
  );
}

function configFromView(view: DatabaseSavedView | null): DatabaseViewConfig {
  if (!view) return EMPTY_CONFIG;
  return {
    filters: view.filters ?? {},
    sorts: view.sorts ?? [],
    grouping: view.grouping ?? {},
    display: view.display ?? {},
    layout: view.layout ?? "table",
  };
}

function inferVisibleFields(
  fields: DatabaseFieldDefinition[],
  display: DatabaseViewDisplayConfig,
): string[] {
  if (display.visible_fields && display.visible_fields.length > 0) return display.visible_fields;
  const defaults: string[] = [];
  for (const field of fields) {
    if (field.display_default) defaults.push(field.slug);
  }
  if (defaults.length > 0) return defaults;
  return fields.slice(0, 8).map((field) => field.slug);
}

function orderFields(
  fields: DatabaseFieldDefinition[],
  visibleSlugs: string[],
  display: DatabaseViewDisplayConfig,
): DatabaseFieldDefinition[] {
  const bySlug = new Map(fields.map((field) => [field.slug, field]));
  const order = display.field_order?.length ? display.field_order : visibleSlugs;
  const visible = new Set(visibleSlugs);
  const seen = new Set<string>();
  const ordered: DatabaseFieldDefinition[] = [];
  const missing: DatabaseFieldDefinition[] = [];
  for (const slug of order) {
    if (!visible.has(slug)) continue;
    const field = bySlug.get(slug);
    if (!field) continue;
    ordered.push(field);
    seen.add(slug);
  }
  for (const slug of visibleSlugs) {
    if (seen.has(slug)) continue;
    const field = bySlug.get(slug);
    if (field) missing.push(field);
  }
  return [...ordered, ...missing];
}

function deriveFilterValueOptions(
  fields: DatabaseFieldDefinition[],
  rows: DatabaseRow[],
): FilterValueOptionsByField {
  const out: FilterValueOptionsByField = {};
  for (const field of fields) {
    const counts = new Map<string, FilterValueOption>();
    for (const row of rows) {
      const value = row.values[field.slug];
      const values = Array.isArray(value) ? value : [value];
      for (const item of values) {
        if (!isFilterPrimitive(item) || item === "" || item === null) continue;
        const key = optionKey(item);
        const existing = counts.get(key);
        if (existing) {
          existing.count += 1;
        } else {
          counts.set(key, {
            value: item,
            label: formatOptionLabel(field, item),
            count: 1,
          });
        }
      }
    }
    if (field.value_type === "bool" && counts.size === 0) {
      counts.set(optionKey(true), { value: true, label: "Yes", count: 0 });
      counts.set(optionKey(false), { value: false, label: "No", count: 0 });
    }
    const options = Array.from(counts.values()).sort(
      (a, b) => b.count - a.count || a.label.localeCompare(b.label),
    );
    if (options.length > 0) out[field.slug] = options.slice(0, 40);
  }
  return out;
}

function inputTypeForField(field: DatabaseFieldDefinition): React.HTMLInputTypeAttribute {
  if (
    field.value_type === "number" ||
    field.value_type === "duration" ||
    field.value_type === "currency"
  ) {
    return "number";
  }
  if (field.value_type === "datetime") return "datetime-local";
  if (field.value_type === "url") return "url";
  return "text";
}

function formatChipLabel(
  chip: FilterChip,
  fields: DatabaseFieldDefinition[],
  optionsFor: (slug: string) => FilterValueOption[],
): string {
  const { leaf } = chip;
  const field = fields.find((item) => item.slug === leaf.field);
  const label = field?.label ?? leaf.field;
  const op = operatorLabel(leaf.op, field?.value_type ?? "text");
  if (!operatorNeedsValue(leaf.op)) return `${label} ${op}`;
  return `${label} ${op} ${formatFilterValue(leaf.value, field, optionsFor(leaf.field))}`;
}

function formatSortRule(sort: DatabaseSortRule, fields: DatabaseFieldDefinition[]): string {
  return `${fieldLabel(fields, sort.field)} ${sort.direction === "asc" ? "ascending" : "descending"}`;
}

function fieldLabel(fields: DatabaseFieldDefinition[], slug: string): string {
  return fields.find((field) => field.slug === slug)?.label ?? slug;
}

function formatOptionLabel(field: DatabaseFieldDefinition, value: FilterPrimitive): string {
  if (value === null || value === "") return "Empty";
  if (field.value_type === "bool") return value ? "Yes" : "No";
  if (field.value_type === "duration" && typeof value === "number") return formatDuration(value);
  if (field.value_type === "currency" && typeof value === "number") return formatCurrency(value);
  return formatValue(value);
}

function formatEditableValue(value: unknown): string {
  if (value == null) return "";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function formatRowCount(count: number): string {
  return `${count.toLocaleString()} ${count === 1 ? "row" : "rows"}`;
}

function formatValueType(value: DatabaseFieldValueType): string {
  return value.replaceAll("_", " ");
}

function filterFieldsByQuery(
  fields: DatabaseFieldDefinition[],
  query: string,
): DatabaseFieldDefinition[] {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return fields;
  return fields.filter((field) =>
    `${field.label} ${field.slug} ${field.resource_family} ${field.value_type}`
      .toLowerCase()
      .includes(normalized),
  );
}

function groupFieldsByResource(
  fields: DatabaseFieldDefinition[],
): [string, DatabaseFieldDefinition[]][] {
  const groups = new Map<string, DatabaseFieldDefinition[]>();
  for (const field of fields) {
    const key = field.resource_family || "common";
    const next = groups.get(key) ?? [];
    next.push(field);
    groups.set(key, next);
  }
  return Array.from(groups.entries()).sort(([a], [b]) => {
    if (a === "common") return -1;
    if (b === "common") return 1;
    return a.localeCompare(b);
  });
}

function rowWithAnnotationValue(
  row: DatabaseRow,
  field: DatabaseFieldDefinition,
  value: unknown,
): DatabaseRow {
  const fieldId = field.slug.startsWith("annotation:") ? field.slug.slice("annotation:".length) : "";
  return {
    ...row,
    values: { ...row.values, [field.slug]: value },
    annotations: fieldId ? { ...(row.annotations ?? {}), [fieldId]: value } : row.annotations,
  };
}

function parseEditableValue(field: DatabaseFieldDefinition, value: string): unknown {
  if (value === "") return null;
  if (
    field.value_type === "number" ||
    field.value_type === "duration" ||
    field.value_type === "currency"
  ) {
    const parsed = Number(value);
    return Number.isNaN(parsed) ? value : parsed;
  }
  if (field.value_type === "json") {
    try {
      return JSON.parse(value);
    } catch {
      return value;
    }
  }
  return value;
}
