/**
 * Nested AND/OR filter tree model for database views (Project 019, Phase 2 / A1).
 *
 * Pure (no JSX) so it can be imported anywhere without tripping React Fast
 * Refresh's "only export components" rule. The serialized shape mirrors the
 * backend predicate tree consumed by `_validate_filter_tree` / the SQL compiler:
 *
 *   FilterNode  = FilterLeaf | FilterGroup
 *   FilterGroup = { and: FilterNode[] } | { or: FilterNode[] }
 *   FilterLeaf  = { field, op, value? }
 *
 * In memory we normalize everything into a root group with stable ids so React
 * keys stay stable across edits. Parsing is backward-compatible: a bare leaf or
 * a flat `{ and: [...] }` both round-trip, and `{}` means "no filter".
 */

import type {
  DatabaseFacetValue,
  DatabaseFieldDefinition,
  DatabaseFieldValueType,
} from "@/lib/api/database-views";

export type FilterPrimitive = string | number | boolean | null;
export type FilterValue = FilterPrimitive | FilterPrimitive[];
export type FilterJoiner = "and" | "or";

export interface FilterLeaf {
  kind: "leaf";
  id: string;
  field: string;
  op: string;
  value?: FilterValue;
}

export interface FilterGroup {
  kind: "group";
  id: string;
  joiner: FilterJoiner;
  children: FilterNode[];
}

export type FilterNode = FilterLeaf | FilterGroup;

export interface FilterValueOption {
  value: FilterPrimitive;
  label: string;
  count: number;
}

export type FilterValueOptionsByField = Record<string, FilterValueOption[]>;

export interface FilterChip {
  leaf: FilterLeaf;
  /** The joiner of the leaf's enclosing group ("and"/"or"). */
  joiner: FilterJoiner;
  /** True when the leaf lives inside an OR group, so the bar can prefix it. */
  inOrGroup: boolean;
}

/** Notion's practical nesting limit: the root counts as depth 0. */
export const MAX_GROUP_DEPTH = 3;

const VALUE_OPTION_TYPES = new Set<DatabaseFieldValueType>(["enum", "relation", "bool"]);

let nodeIdCounter = 0;
function nextNodeId(): string {
  nodeIdCounter += 1;
  return `fn-${nodeIdCounter}`;
}

// ---------------------------------------------------------------------------
// Parse / serialize — round-trip the backend tree shape.
// ---------------------------------------------------------------------------

/** Parse the serialized filter tree into a normalized root group. */
export function parseFilterTree(filters: Record<string, unknown> | undefined): FilterGroup {
  const node = filters ? parseNode(filters) : null;
  if (!node) return emptyGroup("and");
  if (node.kind === "group") return node;
  return { kind: "group", id: nextNodeId(), joiner: "and", children: [node] };
}

function parseNode(raw: Record<string, unknown>): FilterNode | null {
  for (const joiner of ["and", "or"] as const) {
    if (Array.isArray(raw[joiner])) {
      const children = (raw[joiner] as unknown[])
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
        .map((item) => parseNode(item))
        .filter((item): item is FilterNode => item !== null);
      return { kind: "group", id: nextNodeId(), joiner, children };
    }
  }
  if (typeof raw.field === "string" && raw.field) {
    return {
      kind: "leaf",
      id: nextNodeId(),
      field: raw.field,
      op: String(raw.op ?? "eq"),
      value: normalizeFilterValue(raw.value),
    };
  }
  return null;
}

/** Serialize a normalized root group back to the backend tree shape. */
export function serializeFilterTree(group: FilterGroup): Record<string, unknown> {
  const serialized = serializeNode(group);
  return serialized && typeof serialized === "object" ? (serialized as Record<string, unknown>) : {};
}

function serializeNode(node: FilterNode): Record<string, unknown> | null {
  if (node.kind === "leaf") {
    if (!node.field || !node.op) return null;
    if (!operatorNeedsValue(node.op)) {
      return { field: node.field, op: node.op };
    }
    if (isMultiOperator(node.op)) {
      return {
        field: node.field,
        op: node.op,
        value: Array.isArray(node.value) ? node.value : compactArray(node.value),
      };
    }
    return {
      field: node.field,
      op: node.op,
      value: Array.isArray(node.value) ? node.value[0] : (node.value ?? ""),
    };
  }
  const children = node.children
    .map((child) => serializeNode(child))
    .filter((child): child is Record<string, unknown> => child !== null);
  if (children.length === 0) return null;
  // Collapse a single-child group so the serialized tree stays flat where it can.
  if (children.length === 1) return children[0];
  return { [node.joiner]: children };
}

// ---------------------------------------------------------------------------
// Tree mutation helpers — pure, return a new tree with stable ids preserved.
// ---------------------------------------------------------------------------

export function emptyGroup(joiner: FilterJoiner): FilterGroup {
  return { kind: "group", id: nextNodeId(), joiner, children: [] };
}

/** Walk the tree, replacing the node whose id matches; prune emptied groups. */
export function updateNode(
  group: FilterGroup,
  id: string,
  updater: (node: FilterNode) => FilterNode | null,
): FilterGroup {
  const next: FilterNode[] = [];
  for (const child of group.children) {
    if (child.id === id) {
      const replaced = updater(child);
      if (replaced) next.push(replaced);
      continue;
    }
    if (child.kind === "group") {
      const updated = updateNode(child, id, updater);
      // Drop nested groups that lost all their children.
      if (updated.children.length > 0) next.push(updated);
      continue;
    }
    next.push(child);
  }
  return { ...group, children: next };
}

export function addNode(group: FilterGroup, parentId: string, node: FilterNode): FilterGroup {
  if (group.id === parentId) {
    return { ...group, children: [...group.children, node] };
  }
  return {
    ...group,
    children: group.children.map((child) =>
      child.kind === "group" ? addNode(child, parentId, node) : child,
    ),
  };
}

export function setJoiner(group: FilterGroup, id: string, joiner: FilterJoiner): FilterGroup {
  if (group.id === id) return { ...group, joiner };
  return {
    ...group,
    children: group.children.map((child) =>
      child.kind === "group" ? setJoiner(child, id, joiner) : child,
    ),
  };
}

/** Count leaves across the whole tree (used for the toolbar badge). */
export function countFilterLeaves(group: FilterGroup): number {
  let total = 0;
  for (const child of group.children) {
    total += child.kind === "leaf" ? 1 : countFilterLeaves(child);
  }
  return total;
}

/**
 * Flatten the tree into one chip per leaf, in document order, carrying the
 * enclosing group's joiner so the query bar can render "Any of" prefixes for
 * OR groups. Reads as a sentence, stays removable.
 */
export function flattenFilterChips(group: FilterGroup): FilterChip[] {
  const chips: FilterChip[] = [];
  const walk = (node: FilterGroup) => {
    for (const child of node.children) {
      if (child.kind === "leaf") {
        chips.push({ leaf: child, joiner: node.joiner, inOrGroup: node.joiner === "or" });
      } else {
        walk(child);
      }
    }
  };
  walk(group);
  return chips;
}

/** Remove the leaf with `id`, then prune any group left without children. */
export function removeLeafById(group: FilterGroup, id: string): FilterGroup {
  return updateNode(group, id, () => null);
}

// ---------------------------------------------------------------------------
// Value-option helpers (facets take precedence over client-derived options).
// ---------------------------------------------------------------------------

export function operatorNeedsValue(op: string): boolean {
  return op !== "is_empty" && op !== "is_not_empty";
}

export function isMultiOperator(op: string): boolean {
  return op === "in" || op === "not_in";
}

export function isFilterPrimitive(value: unknown): value is FilterPrimitive {
  return (
    value === null ||
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  );
}

export function compactArray(value: FilterValue | undefined): FilterPrimitive[] {
  if (Array.isArray(value)) return value;
  return isFilterPrimitive(value) && value !== "" && value !== null ? [value] : [];
}

export function normalizeFilterValue(value: unknown): FilterValue | undefined {
  if (Array.isArray(value)) {
    return value.filter((item): item is FilterPrimitive => isFilterPrimitive(item)).map((item) => item);
  }
  return isFilterPrimitive(value) ? value : value == null ? undefined : String(value);
}

export function optionKey(value: unknown): string {
  return `${typeof value}:${String(value)}`;
}

export function sameFilterValue(a: FilterValue | undefined, b: FilterPrimitive): boolean {
  return !Array.isArray(a) && optionKey(a) === optionKey(b);
}

function preferredOperator(field: DatabaseFieldDefinition): string {
  if (field.value_type === "text" || field.value_type === "url" || field.value_type === "json") {
    return field.filter_ops.includes("contains") ? "contains" : (field.filter_ops[0] ?? "eq");
  }
  return field.filter_ops.includes("eq") ? "eq" : (field.filter_ops[0] ?? "eq");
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

/** Build a leaf with a sensible default operator + value for the field. */
export function defaultFilterLeaf(
  field: DatabaseFieldDefinition,
  options: FilterValueOption[],
): FilterLeaf {
  const op = preferredOperator(field);
  return normalizeLeafForField(
    {
      kind: "leaf",
      id: nextNodeId(),
      field: field.slug,
      op,
      value: defaultFilterValue(field, op, options),
    },
    field,
    options,
  );
}

export function newFilterGroup(leaf: FilterLeaf): FilterGroup {
  return { kind: "group", id: nextNodeId(), joiner: "and", children: [leaf] };
}

export function withLeafId(leaf: FilterLeaf, id: string): FilterLeaf {
  return { ...leaf, id };
}

export function normalizeLeafForField(
  leaf: FilterLeaf,
  field: DatabaseFieldDefinition,
  options: FilterValueOption[],
): FilterLeaf {
  const op = field.filter_ops.includes(leaf.op) ? leaf.op : preferredOperator(field);
  if (!operatorNeedsValue(op)) {
    return { kind: "leaf", id: leaf.id, field: field.slug, op };
  }
  const existing = leaf.value;
  const value =
    existing === undefined || existing === ""
      ? defaultFilterValue(field, op, options)
      : normalizeFilterValueForField(field, op, existing);
  return { kind: "leaf", id: leaf.id, field: field.slug, op, value };
}

export function shouldUseValueOptions(
  field: DatabaseFieldDefinition,
  op: string,
  options: FilterValueOption[],
): boolean {
  if (options.length === 0) return false;
  if (!operatorNeedsValue(op)) return false;
  if (VALUE_OPTION_TYPES.has(field.value_type)) return true;
  return (op === "eq" || op === "neq" || isMultiOperator(op)) && options.length <= 20;
}

export function parseFilterInput(field: DatabaseFieldDefinition, value: string): FilterPrimitive {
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

export function inputTypeForField(field: DatabaseFieldDefinition): string {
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

/** Map server facets onto the value-option shape value pickers consume. */
export function facetsToOptions(facets: DatabaseFacetValue[] | undefined): FilterValueOption[] {
  if (!facets) return [];
  return facets.map((facet) => ({ value: facet.value, label: facet.label, count: facet.count }));
}

/**
 * Resolve value options for a field: server facets win; otherwise fall back to
 * the client-derived options computed from loaded rows (transient/first paint).
 */
export function resolveValueOptions(
  slug: string,
  facets: FilterValueOptionsByField | undefined,
  derived: FilterValueOptionsByField,
): FilterValueOption[] {
  const fromFacets = facets?.[slug];
  if (fromFacets && fromFacets.length > 0) return fromFacets;
  return derived[slug] ?? [];
}

// ---------------------------------------------------------------------------
// Formatters.
// ---------------------------------------------------------------------------

export function operatorLabel(op: string, valueType: DatabaseFieldValueType): string {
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

export function formatFilterValue(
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
  return field ? formatOptionLabel(field, value) : formatScalar(value);
}

function formatOptionLabel(field: DatabaseFieldDefinition, value: FilterPrimitive): string {
  if (value === null || value === "") return "Empty";
  if (field.value_type === "bool") return value ? "Yes" : "No";
  if (field.value_type === "duration" && typeof value === "number") return formatDuration(value);
  if (field.value_type === "currency" && typeof value === "number") return formatCurrency(value);
  return formatScalar(value);
}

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

function formatScalar(value: unknown): string {
  if (value == null || value === "") return "-";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

export function filterFieldsByQuery(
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

export function formatValueType(value: DatabaseFieldValueType): string {
  return value.replaceAll("_", " ");
}

export function formatResourceFamilyLabel(value: string): string {
  if (value === "common") return "Common";
  return value
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
