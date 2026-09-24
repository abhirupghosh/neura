"use client";

import { useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  useProductivityDrilldown,
  type DrilldownFilters,
  type DrilldownItems,
  type DrilldownKind,
  type ProductivityWindow,
  type UserScope,
} from "@/lib/api/productivity";
import { cn } from "@/lib/utils";

import { Panel } from "./panel";

export interface DrilldownColumn<T> {
  key: string;
  header: string;
  align?: "left" | "right";
  className?: string;
  cell: (row: T) => ReactNode;
}

interface Props<K extends DrilldownKind> {
  title: string;
  description?: string;
  kind: K;
  scope: UserScope;
  window: ProductivityWindow;
  filters: DrilldownFilters[K];
  columns: DrilldownColumn<DrilldownItems[K]>[];
  rowKey: (row: DrilldownItems[K]) => string;
  enabled: boolean;
  pageSize?: number;
  /** Controls rendered in the panel header (page-specific filters). */
  actions?: ReactNode;
  emptyTitle?: string;
}

/**
 * Cursor-paginated drill-down table. Keeps a stack of cursors so "Previous"
 * works without the API supporting backwards cursors; any change to the
 * query (scope, window, filters) resets to page 1.
 */
export function DrilldownTable<K extends DrilldownKind>({
  title,
  description,
  kind,
  scope,
  window,
  filters,
  columns,
  rowKey,
  enabled,
  pageSize = 50,
  actions,
  emptyTitle,
}: Props<K>) {
  const resetKey = JSON.stringify([kind, scope, window, filters, pageSize]);
  const [pager, setPager] = useState<{ key: string; stack: (string | null)[] }>({
    key: resetKey,
    stack: [null],
  });
  const stack = pager.key === resetKey ? pager.stack : [null];
  const cursor = stack[stack.length - 1];

  const { data, error, isLoading, mutate } = useProductivityDrilldown(
    kind,
    scope,
    window,
    filters,
    { limit: pageSize, cursor },
    enabled,
  );
  const items = data?.items ?? [];

  return (
    <Panel
      title={title}
      description={description}
      actions={actions}
      loading={!enabled || (isLoading && !data)}
      error={error ?? null}
      onRetry={() => void mutate()}
      empty={!!data && items.length === 0 && stack.length === 1}
      emptyTitle={emptyTitle}
      skeletonClassName="h-72"
    >
      <Table data-testid={`drilldown-${kind}`}>
        <TableHeader>
          <TableRow>
            {columns.map((c) => (
              <TableHead key={c.key} className={cn(c.align === "right" && "text-right", c.className)}>
                {c.header}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((row) => (
            <TableRow key={rowKey(row)}>
              {columns.map((c) => (
                <TableCell
                  key={c.key}
                  className={cn(c.align === "right" && "text-right", c.className)}
                  style={c.align === "right" ? { fontVariantNumeric: "tabular-nums" } : undefined}
                >
                  {c.cell(row)}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <div className="mt-3 flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span style={{ fontVariantNumeric: "tabular-nums" }}>Page {stack.length}</span>
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={stack.length <= 1}
            onClick={() => setPager({ key: resetKey, stack: stack.slice(0, -1) })}
          >
            <ChevronLeft aria-hidden className="size-3.5" /> Previous
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={!data?.next_cursor}
            onClick={() =>
              data?.next_cursor &&
              setPager({ key: resetKey, stack: [...stack, data.next_cursor] })
            }
          >
            Next <ChevronRight aria-hidden className="size-3.5" />
          </Button>
        </div>
      </div>
    </Panel>
  );
}
