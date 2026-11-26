"use client";

import * as React from "react";
import { Check, ChevronDown, Plus, Search, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { cn } from "@/lib/utils";
import type { DatabaseFieldDefinition } from "@/lib/api/database-views";
import {
  MAX_GROUP_DEPTH,
  addNode,
  compactArray,
  countFilterLeaves,
  defaultFilterLeaf,
  emptyGroup,
  filterFieldsByQuery,
  formatFilterValue,
  formatResourceFamilyLabel,
  formatValueType,
  inputTypeForField,
  isMultiOperator,
  newFilterGroup,
  normalizeLeafForField,
  operatorLabel,
  operatorNeedsValue,
  optionKey,
  parseFilterInput,
  sameFilterValue,
  setJoiner,
  shouldUseValueOptions,
  updateNode,
  withLeafId,
  type FilterGroup,
  type FilterJoiner,
  type FilterLeaf,
  type FilterValue,
  type FilterValueOption,
} from "./filter-tree";

/**
 * Nested AND/OR filter builder for database views (Project 019, Phase 2 / A1).
 *
 * Pure model logic lives in `./filter-tree`; this module renders the builder
 * UI on top of it. Each group exposes an All/Any toggle (AND ↔ OR), rows of
 * leaf conditions, and "Add condition" / "Add group" affordances up to a
 * Notion-style 3-level practical nesting limit.
 */

export interface DatabaseFilterBuilderProps {
  fields: DatabaseFieldDefinition[];
  root: FilterGroup;
  /** Resolve value options for a field slug (facets-aware, with fallback). */
  optionsFor: (slug: string) => FilterValueOption[];
  onChange: (root: FilterGroup) => void;
}

export function DatabaseFilterBuilder({
  fields,
  root,
  optionsFor,
  onChange,
}: DatabaseFilterBuilderProps) {
  const filterFields = React.useMemo(
    () => fields.filter((field) => field.filter_ops.length > 0),
    [fields],
  );
  const leafCount = countFilterLeaves(root);

  const addLeaf = React.useCallback(
    (parentId: string, fieldSlug?: string) => {
      const field = filterFields.find((item) => item.slug === fieldSlug) ?? filterFields[0];
      if (!field) return;
      onChange(addNode(root, parentId, defaultFilterLeaf(field, optionsFor(field.slug))));
    },
    [filterFields, onChange, optionsFor, root],
  );

  const addGroup = React.useCallback(
    (parentId: string) => {
      const field = filterFields[0];
      if (!field) return;
      onChange(addNode(root, parentId, newFilterGroup(defaultFilterLeaf(field, optionsFor(field.slug)))));
    },
    [filterFields, onChange, optionsFor, root],
  );

  const changeLeaf = React.useCallback(
    (id: string, leaf: FilterLeaf) => {
      const field = filterFields.find((item) => item.slug === leaf.field);
      const normalized = field ? normalizeLeafForField(leaf, field, optionsFor(field.slug)) : leaf;
      onChange(updateNode(root, id, () => normalized));
    },
    [filterFields, onChange, optionsFor, root],
  );

  const removeNode = React.useCallback(
    (id: string) => onChange(updateNode(root, id, () => null)),
    [onChange, root],
  );

  const changeJoiner = React.useCallback(
    (id: string, joiner: FilterJoiner) => onChange(setJoiner(root, id, joiner)),
    [onChange, root],
  );

  return (
    <div className="p-2" data-testid="database-filter-builder">
      <PanelHeader
        title="Filters"
        count={leafCount}
        action={
          leafCount > 0 ? (
            <Button variant="ghost" size="xs" onClick={() => onChange(emptyGroup("and"))}>
              Clear
            </Button>
          ) : null
        }
      />
      <div className="mt-2">
        <GroupEditor
          group={root}
          depth={0}
          isRoot
          filterFields={filterFields}
          optionsFor={optionsFor}
          onChangeLeaf={changeLeaf}
          onRemoveNode={removeNode}
          onChangeJoiner={changeJoiner}
          onAddLeaf={addLeaf}
          onAddGroup={addGroup}
        />
      </div>
    </div>
  );
}

interface GroupEditorProps {
  group: FilterGroup;
  depth: number;
  isRoot: boolean;
  filterFields: DatabaseFieldDefinition[];
  optionsFor: (slug: string) => FilterValueOption[];
  onChangeLeaf: (id: string, leaf: FilterLeaf) => void;
  onRemoveNode: (id: string) => void;
  onChangeJoiner: (id: string, joiner: FilterJoiner) => void;
  onAddLeaf: (parentId: string, fieldSlug?: string) => void;
  onAddGroup: (parentId: string) => void;
}

function GroupEditor({
  group,
  depth,
  isRoot,
  filterFields,
  optionsFor,
  onChangeLeaf,
  onRemoveNode,
  onChangeJoiner,
  onAddLeaf,
  onAddGroup,
}: GroupEditorProps) {
  const canNest = depth + 1 < MAX_GROUP_DEPTH;
  const hasChildren = group.children.length > 0;

  return (
    <div
      className={cn(
        "space-y-2",
        // Nested groups get a quiet left rule + inset, never a heavy admin border.
        !isRoot && "rounded-md border border-border/60 bg-muted/20 p-2",
      )}
      data-testid={isRoot ? "filter-root-group" : "filter-nested-group"}
    >
      {hasChildren && (
        <div className="flex items-center gap-2">
          <JoinerToggle joiner={group.joiner} onChange={(joiner) => onChangeJoiner(group.id, joiner)} />
          <span className="text-2xs text-muted-foreground">
            {group.joiner === "and" ? "all conditions match" : "any condition matches"}
          </span>
          {!isRoot && (
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Remove group"
              className="ml-auto"
              onClick={() => onRemoveNode(group.id)}
            >
              <X className="size-3.5" />
            </Button>
          )}
        </div>
      )}

      <div className={cn("space-y-2", !isRoot && "border-l-2 border-border/60 pl-2")}>
        {group.children.map((child) =>
          child.kind === "leaf" ? (
            <FilterConditionRow
              key={child.id}
              leaf={child}
              filterFields={filterFields}
              optionsFor={optionsFor}
              onChange={(next) => onChangeLeaf(child.id, next)}
              onRemove={() => onRemoveNode(child.id)}
            />
          ) : (
            <GroupEditor
              key={child.id}
              group={child}
              depth={depth + 1}
              isRoot={false}
              filterFields={filterFields}
              optionsFor={optionsFor}
              onChangeLeaf={onChangeLeaf}
              onRemoveNode={onRemoveNode}
              onChangeJoiner={onChangeJoiner}
              onAddLeaf={onAddLeaf}
              onAddGroup={onAddGroup}
            />
          ),
        )}
      </div>

      <div className="flex flex-wrap items-center gap-1">
        <Button variant="ghost" size="xs" aria-label="Add condition" onClick={() => onAddLeaf(group.id)}>
          <Plus className="size-3.5" />
          Add condition
        </Button>
        {canNest && (
          <Button variant="ghost" size="xs" aria-label="Add group" onClick={() => onAddGroup(group.id)}>
            <Plus className="size-3.5" />
            Add group
          </Button>
        )}
      </div>

      {isRoot && !hasChildren && (
        <FilterPropertyList
          fields={filterFields}
          optionsFor={optionsFor}
          onPick={(slug) => onAddLeaf(group.id, slug)}
        />
      )}
    </div>
  );
}

function JoinerToggle({
  joiner,
  onChange,
}: {
  joiner: FilterJoiner;
  onChange: (joiner: FilterJoiner) => void;
}) {
  return (
    <span className="inline-flex h-7 items-center overflow-hidden rounded-md border bg-background text-xs">
      <button
        type="button"
        aria-label="Match all conditions"
        aria-pressed={joiner === "and"}
        className={cn(
          "h-full px-2 outline-none transition-colors focus-visible:ring-ring/50 focus-visible:ring-2px",
          joiner === "and"
            ? "bg-muted font-medium text-foreground"
            : "text-muted-foreground hover:bg-muted/60",
        )}
        onClick={() => onChange("and")}
      >
        All
      </button>
      <button
        type="button"
        aria-label="Match any condition"
        aria-pressed={joiner === "or"}
        className={cn(
          "h-full border-l px-2 outline-none transition-colors focus-visible:ring-ring/50 focus-visible:ring-2px",
          joiner === "or"
            ? "bg-muted font-medium text-foreground"
            : "text-muted-foreground hover:bg-muted/60",
        )}
        onClick={() => onChange("or")}
      >
        Any
      </button>
    </span>
  );
}

function FilterPropertyList({
  fields,
  optionsFor,
  onPick,
}: {
  fields: DatabaseFieldDefinition[];
  optionsFor: (slug: string) => FilterValueOption[];
  onPick: (slug: string) => void;
}) {
  const [query, setQuery] = React.useState("");
  const matching = filterFieldsByQuery(fields, query).slice(0, 16);
  return (
    <div className="border-t pt-2">
      <label className="relative flex h-9 w-full min-w-0 cursor-text items-center border border-border-default bg-bg-field-area pl-5 transition-colors has-[:focus-visible]:ring-1 has-[:focus-visible]:ring-button-border-focus">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          variant="unstyled"
          className="h-full min-w-0 flex-1"
          aria-label="Find filter property"
          value={query}
          placeholder="Filter by property"
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>
      <div className="mt-2 grid max-h-56 gap-1 overflow-auto sm:grid-cols-2">
        {matching.map((field) => {
          const options = optionsFor(field.slug);
          return (
            <button
              type="button"
              key={field.slug}
              aria-label={`Add filter ${field.label}`}
              className="flex min-h-10 items-center justify-between gap-3 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
              onClick={() => onPick(field.slug)}
            >
              <span className="min-w-0">
                <span className="block truncate font-medium">{field.label}</span>
                <span className="block truncate text-2xs text-muted-foreground">
                  {formatValueType(field.value_type)}
                </span>
              </span>
              {options.length > 0 && (
                <span className="shrink-0 tabular-nums text-2xs text-muted-foreground">
                  {options.length}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function FilterConditionRow({
  leaf,
  filterFields,
  optionsFor,
  onChange,
  onRemove,
}: {
  leaf: FilterLeaf;
  filterFields: DatabaseFieldDefinition[];
  optionsFor: (slug: string) => FilterValueOption[];
  onChange: (leaf: FilterLeaf) => void;
  onRemove: () => void;
}) {
  const field = filterFields.find((item) => item.slug === leaf.field) ?? filterFields[0];
  if (!field) return null;
  const options = optionsFor(field.slug);
  return (
    <div className="grid gap-2 rounded-md border bg-background p-2 sm:grid-cols-[minmax(0,1fr)_150px_minmax(0,1fr)_32px]">
      <FieldPickerButton
        fields={filterFields}
        value={leaf.field}
        ariaLabel="Filter field"
        onChange={(fieldSlug) => {
          const nextField = filterFields.find((item) => item.slug === fieldSlug);
          if (!nextField) return;
          onChange(withLeafId(defaultFilterLeaf(nextField, optionsFor(nextField.slug)), leaf.id));
        }}
      />
      <OperatorPickerButton field={field} value={leaf.op} onChange={(op) => onChange({ ...leaf, op })} />
      <FilterValueControl
        field={field}
        leaf={leaf}
        options={options}
        onChange={(value) => onChange({ ...leaf, value })}
      />
      <Button variant="ghost" size="icon-sm" aria-label="Remove filter" onClick={onRemove}>
        <X className="size-4" />
      </Button>
    </div>
  );
}

export function FieldPickerButton({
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
          className="w-full justify-between"
        >
          <span className="-mx-2 flex w-full min-w-0 items-center justify-between gap-1.5 text-sm">
            <span className="truncate">{current?.label ?? emptyLabel}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
          </span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 p-2">
        <label className="relative flex h-8 w-full min-w-0 cursor-text items-center border border-border-default bg-bg-field-area pl-5 transition-colors has-[:focus-visible]:ring-1 has-[:focus-visible]:ring-button-border-focus">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            variant="unstyled"
            size="sm"
            className="h-full min-w-0 flex-1"
            aria-label={`${ariaLabel} search`}
            value={query}
            placeholder="Find property"
            spellCheck={false}
            autoComplete="off"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="mt-2 max-h-60 overflow-auto">
          {filtered.map((field) => (
            <button
              type="button"
              key={field.slug}
              className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
              onClick={() => onChange(field.slug)}
            >
              <span className="min-w-0">
                <span className="block truncate">{field.label}</span>
                <span className="block truncate text-2xs text-muted-foreground">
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
          className="w-full justify-between"
        >
          <span className="-mx-2 flex w-full min-w-0 items-center justify-between gap-1.5 text-sm">
            <span className="truncate">{operatorLabel(value, field.value_type)}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
          </span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-56 p-1">
        {field.filter_ops.map((op) => (
          <button
            type="button"
            key={op}
            className="flex min-h-9 w-full items-center justify-between rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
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

function FilterValueControl({
  field,
  leaf,
  options,
  onChange,
}: {
  field: DatabaseFieldDefinition;
  leaf: FilterLeaf;
  options: FilterValueOption[];
  onChange: (value: FilterValue) => void;
}) {
  if (!operatorNeedsValue(leaf.op)) {
    return (
      <div className="flex h-8 items-center rounded-md border bg-background px-2 text-sm text-muted-foreground">
        No value
      </div>
    );
  }

  const useOptions = shouldUseValueOptions(field, leaf.op, options);
  if (useOptions && isMultiOperator(leaf.op)) {
    return (
      <MultiValuePicker
        field={field}
        value={Array.isArray(leaf.value) ? leaf.value : compactArray(leaf.value)}
        options={options}
        onChange={onChange}
      />
    );
  }

  if (useOptions) {
    return (
      <SingleValuePicker
        field={field}
        value={Array.isArray(leaf.value) ? leaf.value[0] : leaf.value}
        options={options}
        onChange={onChange}
      />
    );
  }

  return (
    <Input
      size="sm"
      aria-label="Filter value"
      type={inputTypeForField(field)}
      value={formatEditableInput(leaf.value)}
      spellCheck={false}
      autoComplete="off"
      onChange={(event) => onChange(parseFilterInput(field, event.currentTarget.value))}
    />
  );
}

function formatEditableInput(value: FilterValue | undefined): string {
  if (value == null) return "";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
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
          className="w-full justify-between"
        >
          <span className="-mx-2 flex w-full min-w-0 items-center justify-between gap-1.5 text-sm">
            <span className="truncate">{formatFilterValue(value, field, options)}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
          </span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-64 p-1">
        {options.map((option) => (
          <button
            type="button"
            key={optionKey(option.value)}
            className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
            onClick={() => onChange(option.value)}
          >
            <span className="truncate">{option.label}</span>
            <span className="flex shrink-0 items-center gap-2">
              <span className="tabular-nums text-2xs text-muted-foreground">{option.count}</span>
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
  value: (string | number | boolean | null)[];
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
          className="w-full justify-between"
        >
          <span className="-mx-2 flex w-full min-w-0 items-center justify-between gap-1.5 text-sm">
            <span className="truncate">{formatFilterValue(value, field, options)}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
          </span>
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
              className="flex min-h-9 w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm outline-none hover:bg-muted focus-visible:ring-ring/50 focus-visible:ring-3px"
              onClick={() => {
                const next = checked
                  ? value.filter((item) => optionKey(item) !== key)
                  : [...value, option.value];
                onChange(next);
              }}
            >
              <span className="truncate">{option.label}</span>
              <span className="flex shrink-0 items-center gap-2">
                <span className="tabular-nums text-2xs text-muted-foreground">{option.count}</span>
                {checked && <Check className="size-4 text-muted-foreground" />}
              </span>
            </button>
          );
        })}
      </PopoverContent>
    </Popover>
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
          <span className="rounded-md border px-1.5 py-0 text-3xs tabular-nums text-muted-foreground">
            {count}
          </span>
        )}
      </div>
      {action}
    </div>
  );
}
