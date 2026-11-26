"use client";

import * as React from "react";
import { ChevronRight, PanelRightOpen } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
} from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { DatabaseFieldDefinition, DatabaseRow } from "@/lib/api/database-views";

import { CellValue } from "./cell";
import { formatFieldValue } from "./format";
import type { RowGroup } from "./grouping";

/**
 * A table whose body is split into sticky, collapsible group sections. Each
 * section header spans every column and shows the group label + a tabular
 * count; clicking it toggles the section. Collapsed state is owned by the
 * parent so it survives re-renders and view switches.
 */
export function GroupedGrid({
  groups,
  visibleFields,
  density,
  collapsedKeys,
  onToggleGroup,
  onOpenRow,
}: {
  groups: RowGroup[];
  visibleFields: DatabaseFieldDefinition[];
  density: "compact" | "comfortable";
  collapsedKeys: ReadonlySet<string>;
  onToggleGroup: (key: string) => void;
  onOpenRow: (row: DatabaseRow) => void;
}) {
  const columnCount = visibleFields.length + 1;
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <Table className="table-fixed">
        <thead
          data-slot="table-header"
          className="sticky top-0 z-20 bg-background shadow-border-line [&_tr]:border-b"
        >
          <tr>
            {visibleFields.map((field) => (
              <TableHead
                key={field.slug}
                className="h-9 w-[180px] max-w-[240px] truncate px-3 text-2xs font-medium uppercase"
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
              </TableHead>
            ))}
            <TableHead className="w-11" aria-label="Details" />
          </tr>
        </thead>
        <TableBody>
          {groups.length === 0 ? (
            <TableRow>
              <TableCell
                colSpan={columnCount}
                className="h-32 text-center text-sm"
              >
                <span className="text-muted-foreground">No rows</span>
              </TableCell>
            </TableRow>
          ) : (
            groups.map((group) => (
              <GroupSection
                key={group.key}
                group={group}
                visibleFields={visibleFields}
                density={density}
                columnCount={columnCount}
                collapsed={collapsedKeys.has(group.key)}
                onToggle={() => onToggleGroup(group.key)}
                onOpenRow={onOpenRow}
              />
            ))
          )}
        </TableBody>
      </Table>
    </div>
  );
}

function GroupSection({
  group,
  visibleFields,
  density,
  columnCount,
  collapsed,
  onToggle,
  onOpenRow,
}: {
  group: RowGroup;
  visibleFields: DatabaseFieldDefinition[];
  density: "compact" | "comfortable";
  columnCount: number;
  collapsed: boolean;
  onToggle: () => void;
  onOpenRow: (row: DatabaseRow) => void;
}) {
  const headerId = `group-${group.key}`;
  return (
    <>
      <tr className="border-b" data-testid="database-group-header">
        <TableCell colSpan={columnCount} className="sticky top-9 z-10 p-0">
          <button
            type="button"
            id={headerId}
            aria-expanded={!collapsed}
            className={cn(
              "flex h-9 w-full items-center gap-2 bg-muted/40 px-3 text-left text-xs outline-none",
              "backdrop-blur-sm transition-colors hover:bg-muted/60",
              "focus-visible:ring-ring/50 focus-visible:ring-3px",
            )}
            onClick={onToggle}
          >
            <ChevronRight
              aria-hidden
              className={cn(
                "size-3.5 shrink-0 text-muted-foreground transition-transform duration-150 motion-reduce:transition-none",
                !collapsed && "rotate-90",
              )}
            />
            <span className="truncate font-medium text-foreground">{group.label}</span>
            <span className="tabular-nums text-muted-foreground">{group.count}</span>
          </button>
        </TableCell>
      </tr>
      {!collapsed &&
        group.rows.map((row) => (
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
                  "max-w-[240px] truncate px-3 text-xs",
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
        ))}
    </>
  );
}
