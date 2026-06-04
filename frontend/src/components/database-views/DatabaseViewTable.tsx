"use client";

import * as React from "react";
import {
  Columns3,
  Filter,
  Group,
  ListFilter,
  PanelRightOpen,
  Plus,
  Rows3,
  Save,
  SlidersHorizontal,
  Type,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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

interface FilterCondition {
  field: string;
  op: string;
  value?: string;
}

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

export function DatabaseViewTable({
  resourceFamilies,
  fieldCatalog,
  rows,
  savedViews,
  activeViewId,
  groups = EMPTY_GROUPS,
  total,
  isLoading = false,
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
    const next = [...filterConditions];
    next[index] = condition;
    patchConfig({ filters: filterFromConditions(next) });
  }

  function removeFilterCondition(index: number) {
    patchConfig({
      filters: filterFromConditions(filterConditions.filter((_, i) => i !== index)),
    });
  }

  function addFilterCondition() {
    const firstField = fieldCatalog.find((field) => field.filter_ops.length > 0);
    if (!firstField) return;
    patchConfig({
      filters: filterFromConditions([
        ...filterConditions,
        { field: firstField.slug, op: firstField.filter_ops[0], value: "" },
      ]),
    });
  }

  function setSortRule(index: number, rule: DatabaseSortRule) {
    const next = [...config.sorts];
    next[index] = rule;
    patchConfig({ sorts: next });
  }

  function addSortRule() {
    const field = fieldCatalog.find((item) => item.sort_allowed);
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
      className="flex min-h-[520px] flex-col overflow-hidden rounded-md border bg-background"
      data-testid="database-view-table"
      data-resource-families={resourceFamilies.join(",")}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/30 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <Rows3 className="size-4 text-muted-foreground" aria-hidden />
          <select
            className="h-8 max-w-[260px] rounded-md border bg-background px-2 text-sm font-medium"
            value={activeView?.id ?? ""}
            aria-label="Saved view"
            onChange={(event) => onViewChange?.(event.target.value)}
          >
            {personalViews.length > 0 && (
              <optgroup label="Personal">
                {personalViews.map((view) => (
                  <option key={view.id} value={view.id}>
                    {view.name}
                  </option>
                ))}
              </optgroup>
            )}
            {projectViews.length > 0 && (
              <optgroup label="Project shared">
                {projectViews.map((view) => (
                  <option key={view.id} value={view.id}>
                    {view.name}
                  </option>
                ))}
              </optgroup>
            )}
          </select>
          <Badge variant="outline" className="hidden text-[11px] sm:inline-flex">
            {total ?? rows.length} rows
          </Badge>
        </div>

        <div className="flex items-center gap-1">
          <ToolbarButton
            active={panel === "fields"}
            label="Fields"
            onClick={() => setPanel(panel === "fields" ? null : "fields")}
          >
            <Columns3 />
          </ToolbarButton>
          <ToolbarButton
            active={panel === "filters"}
            label="Filters"
            onClick={() => setPanel(panel === "filters" ? null : "filters")}
          >
            <Filter />
          </ToolbarButton>
          <ToolbarButton
            active={panel === "sorts"}
            label="Sort"
            onClick={() => setPanel(panel === "sorts" ? null : "sorts")}
          >
            <ListFilter />
          </ToolbarButton>
          <ToolbarButton
            active={panel === "grouping"}
            label="Group"
            onClick={() => setPanel(panel === "grouping" ? null : "grouping")}
          >
            <Group />
          </ToolbarButton>
          <ToolbarButton
            active={panel === "display"}
            label="Display"
            onClick={() => setPanel(panel === "display" ? null : "display")}
          >
            <SlidersHorizontal />
          </ToolbarButton>
          <Button
            variant="outline"
            size="sm"
            onClick={() => onCreateView?.("personal")}
            data-testid="database-create-personal-view"
          >
            <Plus className="size-4" />
            Personal
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => onCreateView?.("project")}
            data-testid="database-create-project-view"
          >
            <Save className="size-4" />
            Project
          </Button>
        </div>
      </div>

      {panel && (
        <div className="border-b bg-background p-3" data-testid={`database-${panel}-panel`}>
          {panel === "fields" && (
            <FieldPanel
              resourceFamilies={resourceFamilies}
              fields={fieldCatalog}
              visibleFieldSlugs={visibleFieldSlugs}
              onToggleField={toggleField}
              projectAnnotationAllowed={Boolean(activeView?.project_id)}
              onCreateAnnotationField={onCreateAnnotationField}
            />
          )}
          {panel === "filters" && (
            <FilterPanel
              fields={fieldCatalog}
              conditions={filterConditions}
              onChange={setFilterCondition}
              onAdd={addFilterCondition}
              onRemove={removeFilterCondition}
            />
          )}
          {panel === "sorts" && (
            <SortPanel
              fields={fieldCatalog}
              sorts={config.sorts}
              onChange={setSortRule}
              onAdd={addSortRule}
              onRemove={removeSortRule}
            />
          )}
          {panel === "grouping" && (
            <GroupingPanel
              fields={fieldCatalog}
              grouping={config.grouping}
              onChange={(grouping) => patchConfig({ grouping })}
            />
          )}
          {panel === "display" && (
            <DisplayPanel
              display={config.display}
              onChange={(display) => patchConfig({ display })}
            />
          )}
        </div>
      )}

      {groups.length > 0 && (
        <div className="flex gap-2 overflow-x-auto border-b px-3 py-2">
          {groups.map((group) => (
            <Badge key={`${group.field}:${group.value}`} variant="secondary">
              {group.value || "Empty"} · {group.count}
            </Badge>
          ))}
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-auto">
        <Table className="table-fixed">
          <TableHeader>
            <TableRow>
              {visibleFields.map((field) => (
                <TableHead
                  key={field.slug}
                  className="h-9 w-[180px] max-w-[220px] truncate text-xs"
                  title={field.label}
                >
                  <span className="inline-flex items-center gap-1">
                    {field.label}
                    {field.edit_policy === "annotation" && (
                      <Badge variant="outline" className="px-1 py-0 text-[10px]">
                        A
                      </Badge>
                    )}
                  </span>
                </TableHead>
              ))}
              <TableHead className="w-10" aria-label="Details" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              <SkeletonRows columns={visibleFields.length + 1} />
            ) : rows.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={visibleFields.length + 1}
                  className="h-28 text-center text-sm text-muted-foreground"
                >
                  No rows
                </TableCell>
              </TableRow>
            ) : (
              rows.map((row) => (
                <TableRow
                  key={row.id}
                  className="cursor-pointer"
                  data-testid="database-row"
                  onClick={() => openRow(row)}
                >
                  {visibleFields.map((field) => (
                    <TableCell
                      key={`${row.id}:${field.slug}`}
                      className={cn(
                        "max-w-[220px] truncate text-xs",
                        (config.display.density ?? "compact") === "compact" && "py-2",
                      )}
                      title={formatValue(row.values[field.slug])}
                    >
                      <CellValue field={field} value={row.values[field.slug]} />
                    </TableCell>
                  ))}
                  <TableCell className="w-10">
                    <Button
                      size="icon-xs"
                      variant="ghost"
                      aria-label="Open row detail"
                      onClick={(event) => {
                        event.stopPropagation();
                        openRow(row);
                      }}
                    >
                      <PanelRightOpen className="size-3" />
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

function ToolbarButton({
  active,
  label,
  onClick,
  children,
}: {
  active: boolean;
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      variant={active ? "secondary" : "ghost"}
      size="sm"
      aria-pressed={active}
      aria-label={label}
      onClick={onClick}
      className="px-2"
    >
      {children}
      <span className="hidden text-xs md:inline">{label}</span>
    </Button>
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
  const [draft, setDraft] = React.useState<DatabaseAnnotationFieldDraft>({
    scope: "personal",
    resource_family: resourceFamilies[0] ?? "code_session",
    label: "",
    value_type: "text",
  });
  const [creating, setCreating] = React.useState(false);
  const canSubmit = draft.label.trim().length > 0 && Boolean(onCreateAnnotationField);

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
    <div className="space-y-3">
      {onCreateAnnotationField && (
        <div className="grid gap-2 rounded-md border bg-muted/20 p-2 text-xs md:grid-cols-[minmax(160px,1fr)_120px_140px_120px_auto]">
          <label className="min-w-0">
            <span className="sr-only">Annotation field label</span>
            <input
              className="h-8 w-full rounded-md border bg-background px-2"
              aria-label="Annotation field label"
              value={draft.label}
              placeholder="Add annotation field"
              onChange={(event) =>
                setDraft((current) => ({ ...current, label: event.target.value }))
              }
            />
          </label>
          <select
            className="h-8 rounded-md border bg-background px-2"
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
                {type}
              </option>
            ))}
          </select>
          <select
            className="h-8 rounded-md border bg-background px-2"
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
                {family.replaceAll("_", " ")}
              </option>
            ))}
          </select>
          <select
            className="h-8 rounded-md border bg-background px-2"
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
      )}
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {fields.map((field) => (
          <label
            key={field.slug}
            className="flex min-w-0 items-center gap-2 rounded-md border px-2 py-1.5 text-xs"
          >
            <input
              type="checkbox"
              checked={visibleFieldSlugs.includes(field.slug)}
              onChange={() => onToggleField(field.slug)}
            />
            <span className="truncate">{field.label}</span>
            {field.edit_policy === "annotation" && (
              <Badge variant="outline" className="ml-auto px-1 py-0 text-[10px]">
                A
              </Badge>
            )}
          </label>
        ))}
      </div>
    </div>
  );
}

function FilterPanel({
  fields,
  conditions,
  onChange,
  onAdd,
  onRemove,
}: {
  fields: DatabaseFieldDefinition[];
  conditions: FilterCondition[];
  onChange: (index: number, condition: FilterCondition) => void;
  onAdd: () => void;
  onRemove: (index: number) => void;
}) {
  const filterFields = fields.filter((field) => field.filter_ops.length > 0);
  return (
    <div className="space-y-2">
      {conditions.map((condition, index) => {
        const field = fields.find((item) => item.slug === condition.field) ?? filterFields[0];
        return (
          <div
            key={`${condition.field}:${index}`}
            className="grid grid-cols-[minmax(0,1fr)_130px_minmax(120px,1fr)_32px] gap-2"
          >
            <select
              className="h-8 rounded-md border bg-background px-2 text-xs"
              value={condition.field}
              aria-label={`Filter ${index + 1} field`}
              onChange={(event) => {
                const nextField = fields.find((item) => item.slug === event.target.value);
                onChange(index, {
                  field: event.target.value,
                  op: nextField?.filter_ops[0] ?? "eq",
                  value: "",
                });
              }}
            >
              {filterFields.map((item) => (
                <option key={item.slug} value={item.slug}>
                  {item.label}
                </option>
              ))}
            </select>
            <select
              className="h-8 rounded-md border bg-background px-2 text-xs"
              value={condition.op}
              aria-label={`Filter ${index + 1} operator`}
              onChange={(event) => onChange(index, { ...condition, op: event.target.value })}
            >
              {(field?.filter_ops ?? ["eq"]).map((op) => (
                <option key={op} value={op}>
                  {op}
                </option>
              ))}
            </select>
            <input
              className="h-8 rounded-md border bg-background px-2 text-xs"
              value={condition.value ?? ""}
              aria-label={`Filter ${index + 1} value`}
              onChange={(event) => onChange(index, { ...condition, value: event.target.value })}
            />
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={`Remove filter ${index + 1}`}
              onClick={() => onRemove(index)}
            >
              <X className="size-4" />
            </Button>
          </div>
        );
      })}
      <Button variant="outline" size="sm" aria-label="Add filter" onClick={onAdd}>
        <Plus className="size-4" />
        Filter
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
  onAdd: () => void;
  onRemove: (index: number) => void;
}) {
  const sortableFields = fields.filter((field) => field.sort_allowed);
  return (
    <div className="space-y-2">
      {sorts.map((sort, index) => (
        <div
          key={`${sort.field}:${index}`}
          className="grid grid-cols-[minmax(0,1fr)_120px_32px] gap-2"
        >
          <select
            className="h-8 rounded-md border bg-background px-2 text-xs"
            value={sort.field}
            aria-label={`Sort ${index + 1} field`}
            onChange={(event) => onChange(index, { ...sort, field: event.target.value })}
          >
            {sortableFields.map((field) => (
              <option key={field.slug} value={field.slug}>
                {field.label}
              </option>
            ))}
          </select>
          <select
            className="h-8 rounded-md border bg-background px-2 text-xs"
            value={sort.direction}
            aria-label={`Sort ${index + 1} direction`}
            onChange={(event) =>
              onChange(index, { ...sort, direction: event.target.value as "asc" | "desc" })
            }
          >
            <option value="asc">Asc</option>
            <option value="desc">Desc</option>
          </select>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={`Remove sort ${index + 1}`}
            onClick={() => onRemove(index)}
          >
            <X className="size-4" />
          </Button>
        </div>
      ))}
      <Button variant="outline" size="sm" aria-label="Add sort" onClick={onAdd}>
        <Plus className="size-4" />
        Sort
      </Button>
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
    <div className="flex max-w-md items-center gap-2">
      <select
        className="h-8 flex-1 rounded-md border bg-background px-2 text-xs"
        value={String(grouping.field ?? "")}
        aria-label="Group field"
        onChange={(event) => onChange(event.target.value ? { field: event.target.value } : {})}
      >
        <option value="">None</option>
        {groupableFields.map((field) => (
          <option key={field.slug} value={field.slug}>
            {field.label}
          </option>
        ))}
      </select>
      <Button variant="ghost" size="sm" onClick={() => onChange({})}>
        Clear
      </Button>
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
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        variant={(display.density ?? "compact") === "compact" ? "secondary" : "outline"}
        size="sm"
        onClick={() => onChange({ ...display, density: "compact" })}
      >
        Compact
      </Button>
      <Button
        variant={display.density === "comfortable" ? "secondary" : "outline"}
        size="sm"
        onClick={() => onChange({ ...display, density: "comfortable" })}
      >
        Comfortable
      </Button>
    </div>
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
  return <span>{formatValue(value)}</span>;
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
      {Array.from({ length: 6 }).map((_, rowIndex) => (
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
          <p className="text-xs text-muted-foreground">{row.resource_family}</p>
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
                <span className="min-w-0 break-words">{formatValue(row.values[field.slug])}</span>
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

  const inputType =
    field.value_type === "number" ||
    field.value_type === "duration" ||
    field.value_type === "currency"
      ? "number"
      : field.value_type === "datetime"
        ? "datetime-local"
        : "text";

  return (
    <input
      className="h-8 min-w-0 rounded-md border bg-background px-2 text-xs"
      type={inputType}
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
      .filter((item): item is FilterCondition => Boolean(item && typeof item === "object"))
      .map((item) => ({
        field: String(item.field ?? ""),
        op: String(item.op ?? "eq"),
        value: item.value == null ? "" : String(item.value),
      }));
  }
  if (typeof filters.field === "string") {
    return [
      {
        field: filters.field,
        op: String(filters.op ?? "eq"),
        value: filters.value == null ? "" : String(filters.value),
      },
    ];
  }
  return [];
}

function filterFromConditions(conditions: FilterCondition[]): Record<string, unknown> {
  const clean = conditions.filter((condition) => condition.field && condition.op);
  if (clean.length === 0) return {};
  const records = clean.map((condition) => ({
    field: condition.field,
    op: condition.op,
    value: condition.value ?? "",
  }));
  if (records.length === 1) return records[0];
  return { and: records };
}

function formatValue(value: unknown): string {
  if (value == null || value === "") return "—";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string") {
    if (/^\d{4}-\d{2}-\d{2}T/.test(value)) {
      const date = new Date(value);
      if (!Number.isNaN(date.getTime())) return date.toLocaleString();
    }
    return value;
  }
  if (Array.isArray(value)) return value.filter(Boolean).join(", ") || "—";
  return JSON.stringify(value);
}

function formatEditableValue(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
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
