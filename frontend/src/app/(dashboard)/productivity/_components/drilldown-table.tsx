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
  /**
   * The column that carries the row's meaning (a prompt, a question, a PR
   * title). On phones rows render as cards and this column leads the card
   * at full width; the rest become a label/value grid underneath.
   */
  primary?: boolean;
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
  const [pager, setPager] = useState<{ key: string; stack: (string | null)[] }>(
    {
      key: resetKey,
      stack: [null],
    },
  );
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
      {/* Phones: one card per row. A 7-9 column table at 390px hides the
          one column worth reading behind a sideways scroll. */}
      <ul
        data-testid={`drilldown-${kind}-cards`}
        className="flex flex-col divide-y sm:hidden"
      >
        {items.map((row) => {
          const lead = columns.find((c) => c.primary);
          return (
            <li
              key={rowKey(row)}
              className="flex flex-col gap-2 py-3 first:pt-0"
            >
              {lead ? (
                <div className="text-sm [overflow-wrap:anywhere]">
                  {lead.cell(row)}
                </div>
              ) : null}
              <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
                {columns
                  .filter((c) => c !== lead)
                  .map((c) => (
                    <div
                      key={c.key}
                      className="flex min-w-0 items-baseline gap-1.5"
                    >
                      <dt className="shrink-0 text-muted-foreground">
                        {c.header}
                      </dt>
                      <dd
                        className="min-w-0 [overflow-wrap:anywhere]"
                        style={
                          c.align === "right"
                            ? { fontVariantNumeric: "tabular-nums" }
                            : undefined
                        }
                      >
                        {c.cell(row)}
                      </dd>
                    </div>
                  ))}
              </dl>
            </li>
          );
        })}
      </ul>
      <div className="hidden sm:block">
        <Table data-testid={`drilldown-${kind}`}>
          <TableHeader>
            <TableRow>
              {columns.map((c) => (
                <TableHead
                  key={c.key}
                  className={cn(
                    c.align === "right" && "text-right",
                    c.className,
                  )}
                >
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
                    className={cn(
                      c.align === "right" && "text-right",
                      c.className,
                    )}
                    style={
                      c.align === "right"
                        ? { fontVariantNumeric: "tabular-nums" }
                        : undefined
                    }
                  >
                    {c.cell(row)}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <div className="mt-3 flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span style={{ fontVariantNumeric: "tabular-nums" }}>
          Page {stack.length}
        </span>
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={stack.length <= 1}
            onClick={() =>
              setPager({ key: resetKey, stack: stack.slice(0, -1) })
            }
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
