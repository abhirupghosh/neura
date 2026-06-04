"use client";

import * as React from "react";

import { cn } from "@/lib/utils";
import type { DatabaseFieldDefinition, DatabaseRow } from "@/lib/api/database-views";

import { CellValue } from "./cell";
import { formatFieldValue, formatValue } from "./format";
import type { RowGroup } from "./grouping";

const MAX_CARD_DETAIL_FIELDS = 3;

/**
 * Read-only Kanban board: one horizontally-scrolling column per group value,
 * each a vertical stack of compact row cards. v1 has no drag — clicking a card
 * opens the same row detail drawer the table uses.
 */
export function DatabaseBoard({
  groups,
  groupField,
  visibleFields,
  onOpenRow,
}: {
  groups: RowGroup[];
  groupField: string;
  visibleFields: DatabaseFieldDefinition[];
  onOpenRow: (row: DatabaseRow) => void;
}) {
  // Fields shown on each card: skip the grouping field (redundant with the
  // column) and the name (already the card title), keep a calm handful.
  const detailFields = React.useMemo(
    () =>
      visibleFields
        .filter((field) => field.slug !== groupField && field.slug !== "name_or_id")
        .slice(0, MAX_CARD_DETAIL_FIELDS),
    [visibleFields, groupField],
  );
  const nameField = React.useMemo(
    () => visibleFields.find((field) => field.slug === "name_or_id"),
    [visibleFields],
  );

  if (groups.length === 0) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center p-8 text-sm text-muted-foreground">
        No rows
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 gap-3 overflow-x-auto p-3" data-testid="database-board">
      {groups.map((group) => (
        <BoardColumn
          key={group.key}
          group={group}
          nameField={nameField}
          detailFields={detailFields}
          onOpenRow={onOpenRow}
        />
      ))}
    </div>
  );
}

function BoardColumn({
  group,
  nameField,
  detailFields,
  onOpenRow,
}: {
  group: RowGroup;
  nameField: DatabaseFieldDefinition | undefined;
  detailFields: DatabaseFieldDefinition[];
  onOpenRow: (row: DatabaseRow) => void;
}) {
  return (
    <section
      className="flex w-72 shrink-0 flex-col rounded-xl bg-muted/30 shadow-[inset_0_0_0_1px_hsl(var(--border)/0.6)]"
      data-testid="database-board-column"
      aria-label={`${group.label} column`}
    >
      <header className="sticky top-0 z-10 flex items-center gap-2 rounded-t-xl bg-muted/60 px-3 py-2 backdrop-blur-sm">
        <span className="min-w-0 flex-1 truncate text-xs font-semibold text-foreground">
          {group.label}
        </span>
        <span className="tabular-nums text-[11px] text-muted-foreground">{group.count}</span>
      </header>
      <div className="flex flex-col gap-2 overflow-y-auto p-2">
        {group.rows.length === 0 ? (
          <p className="px-1 py-3 text-center text-[11px] text-muted-foreground">No rows on page</p>
        ) : (
          group.rows.map((row) => (
            <BoardCard
              key={row.id}
              row={row}
              nameField={nameField}
              detailFields={detailFields}
              onOpenRow={onOpenRow}
            />
          ))
        )}
      </div>
    </section>
  );
}

function BoardCard({
  row,
  nameField,
  detailFields,
  onOpenRow,
}: {
  row: DatabaseRow;
  nameField: DatabaseFieldDefinition | undefined;
  detailFields: DatabaseFieldDefinition[];
  onOpenRow: (row: DatabaseRow) => void;
}) {
  const title = nameField
    ? formatFieldValue(nameField, row.values[nameField.slug])
    : formatValue(row.values.name_or_id);
  return (
    <button
      type="button"
      data-testid="database-board-card"
      aria-label={`Open ${title}`}
      onClick={() => onOpenRow(row)}
      className={cn(
        "flex flex-col gap-1.5 rounded-lg bg-background p-2.5 text-left",
        "shadow-[0_1px_2px_0_rgb(0_0_0/0.04),0_0_0_1px_hsl(var(--border)/0.7)]",
        "outline-none transition-[transform,box-shadow] duration-150 motion-reduce:transition-none",
        "hover:shadow-[0_2px_6px_0_rgb(0_0_0/0.08),0_0_0_1px_hsl(var(--border))]",
        "active:scale-[0.98] focus-visible:ring-ring/50 focus-visible:ring-[3px]",
      )}
    >
      <span className="truncate text-xs font-medium text-foreground">{title}</span>
      {detailFields.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
          {detailFields.map((field) => (
            <span key={field.slug} className="inline-flex min-w-0 max-w-full items-center">
              <CellValue field={field} value={row.values[field.slug]} />
            </span>
          ))}
        </div>
      )}
    </button>
  );
}
