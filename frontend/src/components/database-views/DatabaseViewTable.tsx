"use client";

import * as React from "react";
import {
  ArrowDownAZ,
  ArrowDownZA,
  Check,
  ChevronDown,
  Columns3,
  Filter,
  Group,
  ListFilter,
  PanelRightOpen,
  Plus,
  Rows3,
  Save,
  Search,
  SlidersHorizontal,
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import type {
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
  DatabaseViewScope,
} from "@/lib/api/database-views";

type ToolbarPanel = "fields" | "filters" | "sorts" | "grouping" | "display" | null;
type FilterPrimitive = string | number | boolean | null;
type FilterValue = FilterPrimitive | FilterPrimitive[];

interface FilterCondition {
  field: string;
  op: string;
  value?: FilterValue;
}

interface FilterValueOption {
  value: FilterPrimitive;
  label: string;
  count: number;
}

type FilterValueOptionsByField = Record<string, FilterValueOption[]>;

const USD_INTEGER_FORMATTER = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

const USD_DECIMAL_FORMATTER = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 2,
});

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
  total?: number;
  isLoading?: boolean;
  projectViewsAllowed?: boolean;
  evidenceByRowId?: Record<string, DatabaseRowEvidence | undefined>;
  loadingEvidenceRowId?: string | null;
  onViewChange?: (viewId: string) => void;
  onConfigChange?: (config: DatabaseViewConfig) => void;
  onCreateView?: (scope: DatabaseViewScope) => void;
  onCreateAnnotationField?: (field: DatabaseAnnotationFieldDraft) => Promise<void> | void;
  onRowEvidenceLoad?: (row: DatabaseRow) => void;
  onAnnotationValueChange?: (
    row: DatabaseRow,
    field: DatabaseFieldDefinition,
    value: unknown,
  ) => Promise<void> | void;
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
const ANNOTATION_VALUE_TYPES: DatabaseFieldValueType[] = [
  "text",
  "number",
  "bool",
  "datetime",
  "url",
  "json",
];
const VALUE_OPTION_TYPES = new Set<DatabaseFieldValueType>([
  "enum",
  "relation",
  "bool",
]);

export function DatabaseViewTable({
  resourceFamilies,
  fieldCatalog,
  rows,
  savedViews,
  activeViewId,
  groups = EMPTY_GROUPS,
  total,
  isLoading = false,
  projectViewsAllowed = false,
  evidenceByRowId = EMPTY_EVIDENCE_BY_ROW_ID,
  loadingEvidenceRowId,
  onViewChange,
  onConfigChange,
  onCreateView,
  onCreateAnnotationField,
  onRowEvidenceLoad,
  onAnnotationValueChange,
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

  const visibleFieldSlugs = React.useMemo(
    () => inferVisibleFields(fieldCatalog, config.display),
    [fieldCatalog, config.display],
  );
  const visibleFields = React.useMemo(
    () => orderFields(fieldCatalog, visibleFieldSlugs, config.display),
    [fieldCatalog, visibleFieldSlugs, config.display],
  );
  const filterConditions = React.useMemo(
    () => conditionsFromFilter(config.filters),
    [config.filters],
  );
  const valueOptionsByField = React.useMemo(
    () => deriveFilterValueOptions(fieldCatalog, rows),
    [fieldCatalog, rows],
  );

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
    patchConfig({
      display: {
        ...config.display,
        visible_fields: nextVisible,
        field_order: nextVisible,
      },
    });
  }

  function setFilterCondition(index: number, condition: FilterCondition) {
    const field = fieldCatalog.find((item) => item.slug === condition.field);
    const next = [...filterConditions];
    next[index] = field
      ? normalizeConditionForField(condition, field, valueOptionsByField[field.slug] ?? [])
      : condition;
    patchConfig({ filters: filterFromConditions(next) });
  }

  function removeFilterCondition(index: number) {
    patchConfig({
      filters: filterFromConditions(filterConditions.filter((_, i) => i !== index)),
    });
  }

  function clearFilters() {
    patchConfig({ filters: {} });
  }

  function addFilterCondition(fieldSlug?: string) {
    const field =
      fieldCatalog.find((item) => item.slug === fieldSlug && item.filter_ops.length > 0) ??
      fieldCatalog.find((item) => item.filter_ops.length > 0);
    if (!field) return;
    patchConfig({
      filters: filterFromConditions([
        ...filterConditions,
        defaultFilterCondition(field, valueOptionsByField[field.slug] ?? []),
      ]),
    });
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
              onViewChange={onViewChange}
            />
            <Badge variant="outline" className="hidden shrink-0 text-[11px] sm:inline-flex">
              {formatRowCount(total ?? rows.length)}
            </Badge>
          </div>

          <div className="flex items-center gap-1 overflow-x-auto lg:justify-end">
            <ToolbarPopoverButton
              active={panel === "filters"}
              count={filterConditions.length}
              icon={<Filter />}
              label="Filters"
              onOpenChange={(open) => setPanel(open ? "filters" : null)}
            >
              <FilterPanel
                fields={fieldCatalog}
                conditions={filterConditions}
                valueOptionsByField={valueOptionsByField}
                onChange={setFilterCondition}
                onAdd={addFilterCondition}
                onRemove={removeFilterCondition}
                onClear={clearFilters}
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
                visibleFieldSlugs={visibleFieldSlugs}
                onToggleField={toggleField}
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
                onChange={(display) => patchConfig({ display })}
              />
            </ToolbarPopoverButton>
            <SaveViewMenu
              projectViewsAllowed={projectViewsAllowed}
              onCreateView={onCreateView}
            />
          </div>
        </div>

        <ActiveQueryBar
          filters={filterConditions}
          sorts={config.sorts}
          grouping={config.grouping}
          fields={fieldCatalog}
          valueOptionsByField={valueOptionsByField}
          total={total ?? rows.length}
          visibleFieldCount={visibleFields.length}
          onRemoveFilter={removeFilterCondition}
          onOpenFilters={() => setPanel("filters")}
        />
      </div>

      {groups.length > 0 && (
        <div className="flex gap-2 overflow-x-auto border-b bg-muted/20 px-3 py-2">
          {groups.map((group) => (
            <Badge key={`${group.field}:${group.value}`} variant="secondary" className="shrink-0">
              {group.value || "Empty"} · {group.count}
            </Badge>
          ))}
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-auto">
        <Table className="table-fixed">
          <TableHeader className="sticky top-0 z-10 bg-background shadow-[0_1px_0_0_hsl(var(--border))]">
            <TableRow className="hover:bg-transparent">
              {visibleFields.map((field) => (
                <TableHead
                  key={field.slug}
                  className="h-9 w-[180px] max-w-[240px] truncate px-3 text-[11px] font-medium uppercase text-muted-foreground"
                  title={field.label}
                >
                  <span className="inline-flex min-w-0 items-center gap-1">
                    <span className="truncate">{field.label}</span>
                    {field.edit_policy === "annotation" && (
                      <Badge variant="outline" className="px-1 py-0 text-[10px]">
                        A
                      </Badge>
                    )}
                  </span>
                </TableHead>
              ))}
              <TableHead className="w-11" aria-label="Details" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              <SkeletonRows columns={visibleFields.length + 1} />
            ) : rows.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={visibleFields.length + 1}
                  className="h-32 text-center text-sm text-muted-foreground"
                >
                  No rows
                </TableCell>
              </TableRow>
            ) : (
              rows.map((row) => (
                <TableRow
                  key={row.id}
                  className="group/row cursor-pointer"
                  data-testid="database-row"
                  onClick={() => openRow(row)}
                >
                  {visibleFields.map((field) => (
                    <TableCell
                      key={`${row.id}:${field.slug}`}
                      className={cn(
                        "max-w-[240px] truncate px-3 text-xs",
                        (config.display.density ?? "compact") === "compact" ? "py-2" : "py-3",
                      )}
                      title={formatFieldValue(field, row.values[field.slug])}
                    >
                      <CellValue field={field} value={row.values[field.slug]} />
                    </TableCell>
                  ))}
                  <TableCell className="w-11 px-2">
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label="Open row detail"
                      className="size-8 opacity-100 md:opacity-0 md:group-hover/row:opacity-100 md:group-focus-within/row:opacity-100"
                      onClick={(event) => {
                        event.stopPropagation();
                        openRow(row);
                      }}
                    >
                      <PanelRightOpen className="size-4" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>

      {selectedRow && (
        <RowDetailDrawer
          row={selectedRow}
          fields={fieldCatalog}
          visibleFields={visibleFields}
          evidence={selectedEvidence}
          loading={loadingEvidenceRowId === selectedRow.id}
          onAnnotationValueChange={handleAnnotationValueChange}
          onClose={() => setSelectedRow(null)}
        />
      )}
    </section>
  );
}

function ViewTabs({
  personalViews,
  projectViews,
  activeViewId,
  onViewChange,
}: {
  personalViews: DatabaseSavedView[];
  projectViews: DatabaseSavedView[];
  activeViewId: string | null;
  onViewChange?: (viewId: string) => void;
}) {
  const views = [...personalViews, ...projectViews];
  return (
    <div
      className="flex min-w-0 items-center gap-1 overflow-x-auto"
      role="tablist"
      aria-label="Saved views"
    >
      {views.map((view) => {
        const active = view.id === activeViewId;
        return (
          <button
            key={view.id}
            type="button"
            role="tab"
            aria-selected={active}
            className={cn(
              "inline-flex h-8 min-w-0 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-sm font-medium outline-none transition-[color,background-color,box-shadow]",
              "focus-visible:ring-ring/50 focus-visible:ring-[3px]",
              active
                ? "bg-muted text-foreground shadow-[inset_0_0_0_1px_hsl(var(--border))]"
                : "text-muted-foreground hover:bg-muted/70 hover:text-foreground",
            )}
            onClick={() => onViewChange?.(view.id)}
          >
            <span className="max-w-[160px] truncate">{view.name}</span>
            {view.scope === "project" && (
              <Badge variant="outline" className="hidden px-1 py-0 text-[10px] sm:inline-flex">
                Shared
              </Badge>
            )}
          </button>
        );
      })}
    </div>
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
          className="h-8 gap-1 px-2.5 text-xs"
        >
          {icon}
          <span className="hidden md:inline">{label}</span>
          {count ? (
            <span className="ml-0.5 tabular-nums text-muted-foreground">{count}</span>
          ) : null}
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
        <Button variant="outline" size="sm" aria-label="Save view" className="h-8 text-xs">
          <Save className="size-4" />
          <span className="hidden sm:inline">Save</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-52 p-1">
        <div className="px-2 py-1.5 text-xs font-medium text-muted-foreground">Save as</div>
        <button
          type="button"
          className="flex min-h-9 w-full items-center rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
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
          className="flex min-h-9 w-full items-center rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px] disabled:pointer-events-none disabled:opacity-50"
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
  filters,
  sorts,
  grouping,
  fields,
  valueOptionsByField,
  total,
  visibleFieldCount,
  onRemoveFilter,
  onOpenFilters,
}: {
  filters: FilterCondition[];
  sorts: DatabaseSortRule[];
  grouping: Record<string, unknown>;
  fields: DatabaseFieldDefinition[];
  valueOptionsByField: FilterValueOptionsByField;
  total: number;
  visibleFieldCount: number;
  onRemoveFilter: (index: number) => void;
  onOpenFilters: () => void;
}) {
  const hasRules = filters.length > 0 || sorts.length > 0 || Boolean(grouping.field);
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
      {filters.map((condition, index) => (
        <RuleChip
          key={`${condition.field}:${condition.op}:${index}`}
          label={formatFilterCondition(condition, fields, valueOptionsByField)}
          onClick={onOpenFilters}
          onRemove={() => onRemoveFilter(index)}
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
  muted,
  onClick,
  onRemove,
}: {
  label: string;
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
      <button
        type="button"
        className="h-full max-w-[280px] truncate px-2 outline-none focus-visible:ring-ring/50 focus-visible:ring-[3px]"
        onClick={onClick}
        disabled={!onClick}
      >
        {label}
      </button>
      {onRemove && (
        <button
          type="button"
          className="flex h-full w-6 items-center justify-center border-l text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-ring/50 focus-visible:ring-[3px]"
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
  visibleFieldSlugs,
  projectAnnotationAllowed,
  onToggleField,
  onCreateAnnotationField,
}: {
  resourceFamilies: DatabaseResourceFamily[];
  fields: DatabaseFieldDefinition[];
  visibleFieldSlugs: string[];
  projectAnnotationAllowed: boolean;
  onToggleField: (slug: string) => void;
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
      <div className="relative mt-2">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          className="h-9 pl-8 text-sm"
          aria-label="Find property"
          value={query}
          placeholder="Find property"
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
        />
      </div>

      <div className="mt-2 max-h-72 overflow-auto rounded-md border">
        {fieldGroups.map(([resource, groupFields]) => (
          <div key={resource}>
            <div className="sticky top-0 z-10 border-b bg-muted px-2 py-1 text-[11px] font-medium uppercase text-muted-foreground">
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
                <span className="shrink-0 text-[11px] text-muted-foreground">
                  {formatValueType(field.value_type)}
                </span>
                {field.edit_policy === "annotation" && (
                  <Badge variant="outline" className="px-1 py-0 text-[10px]">
                    A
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
                className="h-8 text-sm"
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

function FilterPanel({
  fields,
  conditions,
  valueOptionsByField,
  onChange,
  onAdd,
  onRemove,
  onClear,
}: {
  fields: DatabaseFieldDefinition[];
  conditions: FilterCondition[];
  valueOptionsByField: FilterValueOptionsByField;
  onChange: (index: number, condition: FilterCondition) => void;
  onAdd: (fieldSlug?: string) => void;
  onRemove: (index: number) => void;
  onClear: () => void;
}) {
  const [query, setQuery] = React.useState("");
  const filterFields = fields.filter((field) => field.filter_ops.length > 0);
  const matchingFields = filterFieldsByQuery(filterFields, query).slice(0, 16);
  return (
    <div className="p-2">
      <PanelHeader
        title="Filters"
        count={conditions.length}
        action={
          conditions.length > 0 ? (
            <Button variant="ghost" size="xs" onClick={onClear}>
              Clear
            </Button>
          ) : null
        }
      />
      <div className="mt-2 space-y-2">
        {conditions.map((condition, index) => {
          const field = fields.find((item) => item.slug === condition.field) ?? filterFields[0];
          if (!field) return null;
          return (
            <FilterConditionRow
              key={`${condition.field}:${index}`}
              condition={condition}
              field={field}
              fields={filterFields}
              options={valueOptionsByField[field.slug] ?? []}
              valueOptionsByField={valueOptionsByField}
              onChange={(next) => onChange(index, next)}
              onRemove={() => onRemove(index)}
            />
          );
        })}
      </div>
      <div className="mt-3 border-t pt-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="h-9 pl-8 text-sm"
            aria-label="Find filter property"
            value={query}
            placeholder="Filter by property"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="mt-2 grid max-h-56 gap-1 overflow-auto sm:grid-cols-2">
          {matchingFields.map((field) => {
            const options = valueOptionsByField[field.slug] ?? [];
            return (
              <button
                type="button"
                key={field.slug}
                aria-label={`Add filter ${field.label}`}
                className="flex min-h-10 items-center justify-between gap-3 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
                onClick={() => onAdd(field.slug)}
              >
                <span className="min-w-0">
                  <span className="block truncate font-medium">{field.label}</span>
                  <span className="block truncate text-[11px] text-muted-foreground">
                    {formatValueType(field.value_type)}
                  </span>
                </span>
                {options.length > 0 && (
                  <span className="shrink-0 tabular-nums text-[11px] text-muted-foreground">
                    {options.length}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function FilterConditionRow({
  condition,
  field,
  fields,
  options,
  valueOptionsByField,
  onChange,
  onRemove,
}: {
  condition: FilterCondition;
  field: DatabaseFieldDefinition;
  fields: DatabaseFieldDefinition[];
  options: FilterValueOption[];
  valueOptionsByField: FilterValueOptionsByField;
  onChange: (condition: FilterCondition) => void;
  onRemove: () => void;
}) {
  return (
    <div className="grid gap-2 rounded-md border bg-muted/20 p-2 sm:grid-cols-[minmax(0,1fr)_150px_minmax(0,1fr)_32px]">
      <FieldPickerButton
        fields={fields}
        value={condition.field}
        ariaLabel="Filter field"
        onChange={(fieldSlug) => {
          const nextField = fields.find((item) => item.slug === fieldSlug);
          if (!nextField) return;
          onChange(defaultFilterCondition(nextField, valueOptionsByField[nextField.slug] ?? []));
        }}
      />
      <OperatorPickerButton
        field={field}
        value={condition.op}
        onChange={(op) =>
          onChange(
            normalizeConditionForField(
              { ...condition, op },
              field,
              options,
            ),
          )
        }
      />
      <FilterValueControl
        field={field}
        condition={condition}
        options={options}
        onChange={(value) => onChange({ ...condition, value })}
      />
      <Button variant="ghost" size="icon-sm" aria-label="Remove filter" onClick={onRemove}>
        <X className="size-4" />
      </Button>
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
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="h-9 pl-8 text-sm"
            aria-label="Find sort property"
            value={query}
            placeholder="Sort by property"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="mt-2 grid max-h-48 gap-1 overflow-auto sm:grid-cols-2">
          {matchingFields.map((field) => (
            <button
              type="button"
              key={field.slug}
              aria-label={`Add sort ${field.label}`}
              className="flex min-h-10 items-center justify-between gap-3 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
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
  onChange,
}: {
  display: DatabaseViewDisplayConfig;
  onChange: (display: DatabaseViewDisplayConfig) => void;
}) {
  const density = display.density ?? "compact";
  return (
    <div className="p-2">
      <PanelHeader title="Display" />
      <div className="mt-2 grid grid-cols-2 gap-2">
        <button
          type="button"
          className={cn(
            "flex h-10 items-center justify-center rounded-md border text-sm font-medium outline-none focus-visible:ring-ring/50 focus-visible:ring-[3px]",
            density === "compact" ? "bg-muted" : "hover:bg-muted/70",
          )}
          onClick={() => onChange({ ...display, density: "compact" })}
        >
          Compact
        </button>
        <button
          type="button"
          className={cn(
            "flex h-10 items-center justify-center rounded-md border text-sm font-medium outline-none focus-visible:ring-ring/50 focus-visible:ring-[3px]",
            density === "comfortable" ? "bg-muted" : "hover:bg-muted/70",
          )}
          onClick={() => onChange({ ...display, density: "comfortable" })}
        >
          Comfortable
        </button>
      </div>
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
          <Badge variant="outline" className="px-1.5 py-0 text-[10px] tabular-nums">
            {count}
          </Badge>
        )}
      </div>
      {action}
    </div>
  );
}

function FieldPickerButton({
  fields,
  value,
  emptyLabel = "Choose property",
  ariaLabel,
  onChange,
}: {
  fields: DatabaseFieldDefinition[];
  value: string;
  emptyLabel?: string;
  ariaLabel: string;
  onChange: (value: string) => void;
}) {
  const [query, setQuery] = React.useState("");
  const current = fields.find((field) => field.slug === value);
  const filtered = filterFieldsByQuery(fields, query);
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label={ariaLabel}
          className="h-8 w-full justify-between px-2 text-sm"
        >
          <span className="truncate">{current?.label ?? emptyLabel}</span>
          <ChevronDown className="size-3.5 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 p-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            className="h-8 pl-8 text-sm"
            aria-label={`${ariaLabel} search`}
            value={query}
            placeholder="Find property"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="mt-2 max-h-60 overflow-auto">
          {filtered.map((field) => (
            <button
              type="button"
              key={field.slug}
              className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
              onClick={() => onChange(field.slug)}
            >
              <span className="min-w-0">
                <span className="block truncate">{field.label}</span>
                <span className="block truncate text-[11px] text-muted-foreground">
                  {formatResourceFamilyLabel(field.resource_family)}
                </span>
              </span>
              {field.slug === value && <Check className="size-4 text-muted-foreground" />}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function OperatorPickerButton({
  field,
  value,
  onChange,
}: {
  field: DatabaseFieldDefinition;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label="Filter operator"
          className="h-8 w-full justify-between px-2 text-sm"
        >
          <span className="truncate">{operatorLabel(value, field.value_type)}</span>
          <ChevronDown className="size-3.5 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-56 p-1">
        {field.filter_ops.map((op) => (
          <button
            type="button"
            key={op}
            className="flex min-h-9 w-full items-center justify-between rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
            onClick={() => onChange(op)}
          >
            <span>{operatorLabel(op, field.value_type)}</span>
            {op === value && <Check className="size-4 text-muted-foreground" />}
          </button>
        ))}
      </PopoverContent>
    </Popover>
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
      className="h-8 justify-start text-sm"
      onClick={() => onChange(direction === "asc" ? "desc" : "asc")}
    >
      <Icon className="size-4" />
      {direction === "asc" ? "Asc" : "Desc"}
    </Button>
  );
}

function FilterValueControl({
  field,
  condition,
  options,
  onChange,
}: {
  field: DatabaseFieldDefinition;
  condition: FilterCondition;
  options: FilterValueOption[];
  onChange: (value: FilterValue) => void;
}) {
  if (!operatorNeedsValue(condition.op)) {
    return (
      <div className="flex h-8 items-center rounded-md border bg-background px-2 text-sm text-muted-foreground">
        No value
      </div>
    );
  }

  const useOptions = shouldUseValueOptions(field, condition.op, options);
  if (useOptions && isMultiOperator(condition.op)) {
    return (
      <MultiValuePicker
        field={field}
        value={Array.isArray(condition.value) ? condition.value : compactArray(condition.value)}
        options={options}
        onChange={onChange}
      />
    );
  }

  if (useOptions) {
    return (
      <SingleValuePicker
        field={field}
        value={Array.isArray(condition.value) ? condition.value[0] : condition.value}
        options={options}
        onChange={onChange}
      />
    );
  }

  return (
    <Input
      className="h-8 text-sm"
      aria-label="Filter value"
      type={inputTypeForField(field)}
      value={formatEditableValue(condition.value)}
      spellCheck={false}
      autoComplete="off"
      onChange={(event) => onChange(parseFilterInput(field, event.currentTarget.value))}
    />
  );
}

function SingleValuePicker({
  field,
  value,
  options,
  onChange,
}: {
  field: DatabaseFieldDefinition;
  value: FilterValue | undefined;
  options: FilterValueOption[];
  onChange: (value: FilterValue) => void;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label="Filter value"
          className="h-8 w-full justify-between px-2 text-sm"
        >
          <span className="truncate">{formatFilterValue(value, field, options)}</span>
          <ChevronDown className="size-3.5 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-64 p-1">
        {options.map((option) => (
          <button
            type="button"
            key={optionKey(option.value)}
            className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
            onClick={() => onChange(option.value)}
          >
            <span className="truncate">{option.label}</span>
            <span className="flex shrink-0 items-center gap-2">
              <span className="tabular-nums text-[11px] text-muted-foreground">
                {option.count}
              </span>
              {sameFilterValue(value, option.value) && (
                <Check className="size-4 text-muted-foreground" />
              )}
            </span>
          </button>
        ))}
      </PopoverContent>
    </Popover>
  );
}

function MultiValuePicker({
  field,
  value,
  options,
  onChange,
}: {
  field: DatabaseFieldDefinition;
  value: FilterPrimitive[];
  options: FilterValueOption[];
  onChange: (value: FilterValue) => void;
}) {
  const selected = new Set(value.map(optionKey));
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label="Filter value"
          className="h-8 w-full justify-between px-2 text-sm"
        >
          <span className="truncate">{formatFilterValue(value, field, options)}</span>
          <ChevronDown className="size-3.5 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-64 p-1">
        {options.map((option) => {
          const key = optionKey(option.value);
          const checked = selected.has(key);
          return (
            <button
              type="button"
              key={key}
              className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-[3px]"
              onClick={() => {
                const next = checked
                  ? value.filter((item) => optionKey(item) !== key)
                  : [...value, option.value];
                onChange(next);
              }}
            >
              <span className="truncate">{option.label}</span>
              <span className="flex shrink-0 items-center gap-2">
                <span className="tabular-nums text-[11px] text-muted-foreground">
                  {option.count}
                </span>
                {checked && <Check className="size-4 text-muted-foreground" />}
              </span>
            </button>
          );
        })}
      </PopoverContent>
    </Popover>
  );
}

function CellValue({
  field,
  value,
}: {
  field: DatabaseFieldDefinition;
  value: unknown;
}) {
  if (field.slug === "resource" && typeof value === "string") {
    return <Badge variant="outline">{value}</Badge>;
  }
  if (field.slug === "status" && typeof value === "string") {
    return <StatusBadge status={value} />;
  }
  return <span>{formatFieldValue(field, value)}</span>;
}

function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "running" || status === "waiting"
      ? "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300"
      : status === "completed" || status === "released" || status === "pushed"
        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
        : status === "failed" || status === "error"
          ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
          : "border-muted-foreground/30 text-muted-foreground";
  return (
    <Badge variant="outline" className={cn("text-[11px]", tone)}>
      {status}
    </Badge>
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

function RowDetailDrawer({
  row,
  fields,
  visibleFields,
  evidence,
  loading,
  onAnnotationValueChange,
  onClose,
}: {
  row: DatabaseRow;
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
  const visible = visibleFields.length > 0 ? visibleFields : fields.slice(0, 8);
  return (
    <div className="fixed inset-y-0 right-0 z-40 flex w-full max-w-xl flex-col border-l bg-background shadow-xl">
      <div className="flex items-start justify-between gap-3 border-b px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold">{formatValue(row.values.name_or_id)}</p>
          <p className="text-xs text-muted-foreground">
            {formatResourceFamilyLabel(row.resource_family)}
          </p>
        </div>
        <Button variant="ghost" size="icon-sm" aria-label="Close row detail" onClick={onClose}>
          <X className="size-4" />
        </Button>
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-auto p-4" data-testid="database-row-drawer">
        <div className="grid gap-2">
          {visible.map((field) => (
            <div key={field.slug} className="grid grid-cols-[140px_minmax(0,1fr)] gap-3 text-xs">
              <span className="truncate text-muted-foreground">{field.label}</span>
              {field.edit_policy === "annotation" ? (
                <AnnotationValueEditor
                  key={`${row.id}:${field.slug}:${formatEditableValue(row.values[field.slug])}`}
                  field={field}
                  value={row.values[field.slug]}
                  onChange={(value) => onAnnotationValueChange?.(row, field, value)}
                />
              ) : (
                <span className="min-w-0 break-words">
                  {formatFieldValue(field, row.values[field.slug])}
                </span>
              )}
            </div>
          ))}
        </div>
        <div className="border-t pt-4">
          {loading ? (
            <div className="h-16 animate-pulse rounded bg-muted" />
          ) : evidence ? (
            <pre className="max-h-72 overflow-auto rounded-md bg-muted p-3 text-[11px] leading-relaxed">
              {JSON.stringify(evidence, null, 2)}
            </pre>
          ) : (
            <p className="text-xs text-muted-foreground">Evidence unavailable</p>
          )}
        </div>
      </div>
    </div>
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
      className="h-8 min-w-0 text-sm"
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
    layout: "table",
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

function conditionsFromFilter(filters: Record<string, unknown>): FilterCondition[] {
  if (Array.isArray(filters.and)) {
    return filters.and
      .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
      .map((item) => ({
        field: String(item.field ?? ""),
        op: String(item.op ?? "eq"),
        value: normalizeFilterValue(item.value),
      }));
  }
  if (typeof filters.field === "string") {
    return [
      {
        field: filters.field,
        op: String(filters.op ?? "eq"),
        value: normalizeFilterValue(filters.value),
      },
    ];
  }
  return [];
}

function filterFromConditions(conditions: FilterCondition[]): Record<string, unknown> {
  const clean = conditions.filter((condition) => condition.field && condition.op);
  if (clean.length === 0) return {};
  const records = clean.map((condition) => {
    if (!operatorNeedsValue(condition.op)) {
      return { field: condition.field, op: condition.op };
    }
    if (isMultiOperator(condition.op)) {
      return {
        field: condition.field,
        op: condition.op,
        value: Array.isArray(condition.value)
          ? condition.value
          : compactArray(condition.value),
      };
    }
    return {
      field: condition.field,
      op: condition.op,
      value: Array.isArray(condition.value) ? condition.value[0] : (condition.value ?? ""),
    };
  });
  if (records.length === 1) return records[0];
  return { and: records };
}

function defaultFilterCondition(
  field: DatabaseFieldDefinition,
  options: FilterValueOption[],
): FilterCondition {
  const op = preferredOperator(field);
  return normalizeConditionForField(
    {
      field: field.slug,
      op,
      value: defaultFilterValue(field, op, options),
    },
    field,
    options,
  );
}

function normalizeConditionForField(
  condition: FilterCondition,
  field: DatabaseFieldDefinition,
  options: FilterValueOption[],
): FilterCondition {
  const op = field.filter_ops.includes(condition.op) ? condition.op : preferredOperator(field);
  if (!operatorNeedsValue(op)) {
    return { field: field.slug, op };
  }
  const existing = condition.value;
  const value =
    existing === undefined || existing === ""
      ? defaultFilterValue(field, op, options)
      : normalizeFilterValueForField(field, op, existing);
  return { field: field.slug, op, value };
}

function preferredOperator(field: DatabaseFieldDefinition): string {
  if (field.value_type === "text" || field.value_type === "url" || field.value_type === "json") {
    return field.filter_ops.includes("contains") ? "contains" : field.filter_ops[0] ?? "eq";
  }
  return field.filter_ops.includes("eq") ? "eq" : field.filter_ops[0] ?? "eq";
}

function defaultFilterValue(
  field: DatabaseFieldDefinition,
  op: string,
  options: FilterValueOption[],
): FilterValue | undefined {
  if (!operatorNeedsValue(op)) return undefined;
  if (isMultiOperator(op)) return options[0] ? [options[0].value] : [];
  if (VALUE_OPTION_TYPES.has(field.value_type) && options[0]) return options[0].value;
  if (field.value_type === "bool") return true;
  return "";
}

function normalizeFilterValueForField(
  field: DatabaseFieldDefinition,
  op: string,
  value: FilterValue,
): FilterValue {
  if (isMultiOperator(op)) {
    const values = Array.isArray(value) ? value : compactArray(value);
    return values.map((item) => parseFilterInput(field, String(item)));
  }
  if (Array.isArray(value)) {
    return parseFilterInput(field, String(value[0] ?? ""));
  }
  return parseFilterInput(field, String(value ?? ""));
}

function normalizeFilterValue(value: unknown): FilterValue | undefined {
  if (Array.isArray(value)) {
    return value
      .filter((item): item is FilterPrimitive => isFilterPrimitive(item))
      .map((item) => item);
  }
  return isFilterPrimitive(value) ? value : value == null ? undefined : String(value);
}

function isFilterPrimitive(value: unknown): value is FilterPrimitive {
  return (
    value === null ||
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  );
}

function operatorNeedsValue(op: string): boolean {
  return op !== "is_empty" && op !== "is_not_empty";
}

function isMultiOperator(op: string): boolean {
  return op === "in" || op === "not_in";
}

function shouldUseValueOptions(
  field: DatabaseFieldDefinition,
  op: string,
  options: FilterValueOption[],
): boolean {
  if (options.length === 0) return false;
  if (!operatorNeedsValue(op)) return false;
  if (VALUE_OPTION_TYPES.has(field.value_type)) return true;
  return (op === "eq" || op === "neq" || isMultiOperator(op)) && options.length <= 20;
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

function optionKey(value: unknown): string {
  return `${typeof value}:${String(value)}`;
}

function sameFilterValue(a: FilterValue | undefined, b: FilterPrimitive): boolean {
  return !Array.isArray(a) && optionKey(a) === optionKey(b);
}

function compactArray(value: FilterValue | undefined): FilterPrimitive[] {
  if (Array.isArray(value)) return value;
  return isFilterPrimitive(value) && value !== "" && value !== null ? [value] : [];
}

function parseFilterInput(field: DatabaseFieldDefinition, value: string): FilterPrimitive {
  if (value === "") return "";
  if (
    field.value_type === "number" ||
    field.value_type === "duration" ||
    field.value_type === "currency"
  ) {
    const parsed = Number(value);
    return Number.isNaN(parsed) ? value : parsed;
  }
  if (field.value_type === "bool") {
    return value === "true" || value === "Yes";
  }
  return value;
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

function formatFilterCondition(
  condition: FilterCondition,
  fields: DatabaseFieldDefinition[],
  valueOptionsByField: FilterValueOptionsByField,
): string {
  const field = fields.find((item) => item.slug === condition.field);
  const label = field?.label ?? condition.field;
  const op = operatorLabel(condition.op, field?.value_type ?? "text");
  if (!operatorNeedsValue(condition.op)) return `${label} ${op}`;
  return `${label} ${op} ${formatFilterValue(
    condition.value,
    field,
    field ? (valueOptionsByField[field.slug] ?? []) : [],
  )}`;
}

function formatSortRule(sort: DatabaseSortRule, fields: DatabaseFieldDefinition[]): string {
  return `${fieldLabel(fields, sort.field)} ${sort.direction === "asc" ? "ascending" : "descending"}`;
}

function fieldLabel(fields: DatabaseFieldDefinition[], slug: string): string {
  return fields.find((field) => field.slug === slug)?.label ?? slug;
}

function operatorLabel(op: string, valueType: DatabaseFieldValueType): string {
  if (op === "eq") return "is";
  if (op === "neq") return "is not";
  if (op === "contains") return valueType === "json" ? "contains" : "contains";
  if (op === "in") return "is any of";
  if (op === "not_in") return "is none of";
  if (op === "gt") return ">";
  if (op === "gte") return ">=";
  if (op === "lt") return "<";
  if (op === "lte") return "<=";
  if (op === "before") return "before";
  if (op === "after") return "after";
  if (op === "on_or_before") return "on or before";
  if (op === "on_or_after") return "on or after";
  if (op === "is_empty") return "is empty";
  if (op === "is_not_empty") return "is not empty";
  return op.replaceAll("_", " ");
}

function formatFilterValue(
  value: FilterValue | undefined,
  field?: DatabaseFieldDefinition,
  options: FilterValueOption[] = [],
): string {
  if (Array.isArray(value)) {
    if (value.length === 0) return "none";
    return value.map((item) => formatFilterValue(item, field, options)).join(", ");
  }
  if (value === undefined || value === null || value === "") return "empty";
  const option = options.find((item) => sameFilterValue(value, item.value));
  if (option) return option.label;
  return field ? formatOptionLabel(field, value) : formatValue(value);
}

function formatOptionLabel(field: DatabaseFieldDefinition, value: FilterPrimitive): string {
  if (value === null || value === "") return "Empty";
  if (field.value_type === "bool") return value ? "Yes" : "No";
  if (field.value_type === "duration" && typeof value === "number") return formatDuration(value);
  if (field.value_type === "currency" && typeof value === "number") return formatCurrency(value);
  return formatValue(value);
}

function formatFieldValue(field: DatabaseFieldDefinition, value: unknown): string {
  if (field.value_type === "currency" && typeof value === "number") return formatCurrency(value);
  if (field.value_type === "duration" && typeof value === "number") return formatDuration(value);
  return formatValue(value);
}

function formatValue(value: unknown): string {
  if (value == null || value === "") return "-";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string") {
    if (/^\d{4}-\d{2}-\d{2}T/.test(value)) {
      const date = new Date(value);
      if (!Number.isNaN(date.getTime())) return date.toLocaleString();
    }
    return value;
  }
  if (Array.isArray(value)) return value.filter(Boolean).join(", ") || "-";
  return JSON.stringify(value);
}

function formatCurrency(value: number): string {
  return (value >= 10 ? USD_INTEGER_FORMATTER : USD_DECIMAL_FORMATTER).format(value);
}

function formatDuration(value: number): string {
  if (value < 1000) return `${value} ms`;
  const seconds = value / 1000;
  if (seconds < 60) return `${seconds.toFixed(seconds >= 10 ? 0 : 1)} s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return rest ? `${minutes}m ${rest}s` : `${minutes}m`;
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

function formatResourceFamilyLabel(value: string): string {
  if (value === "common") return "Common";
  return value
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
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
