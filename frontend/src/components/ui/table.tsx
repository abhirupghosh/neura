"use client"

import * as React from "react"

import { cn } from "@/lib/utils"

export type TableAlign = "left" | "right" | "center"

export type ColumnDef<TRow = Record<string, unknown>> = {
  /** Unique column key; defaults to the row-object accessor when `cell` is omitted. */
  key: string
  header: React.ReactNode
  align?: TableAlign
  headerClassName?: string
  cellClassName?: string
  /** Custom cell renderer. Receives the full row and its zero-based index. */
  cell?: (row: TRow, index: number) => React.ReactNode
}

export type RowDef = Record<string, unknown> & { id?: string | number }

const ALIGN_CLASS: Record<TableAlign, string> = {
  left: "text-left",
  right: "text-right",
  center: "text-center",
}

type TableProps<TRow extends RowDef = RowDef> = React.ComponentProps<"table"> & {
  /** Data-driven column definitions. When provided alongside `rows`, the
   *  Table auto-renders TableHeader + TableBody. Falls back to children if
   *  either prop is missing.
   */
  columns?: ReadonlyArray<ColumnDef<TRow>>
  rows?: ReadonlyArray<TRow>
  caption?: React.ReactNode
  /** Rendered inside the body when `rows` is provided but empty. */
  emptyState?: React.ReactNode
}

function Table<TRow extends RowDef = RowDef>({
  className,
  columns,
  rows,
  caption,
  emptyState,
  children,
  ...props
}: TableProps<TRow>) {
  const useDataMode = columns != null && rows != null
  return (
    <div
      data-slot="table-container"
      className="relative w-full overflow-x-auto"
    >
      <table
        data-slot="table"
        className={cn("w-full caption-bottom text-body-sm", className)}
        {...props}
      >
        {useDataMode ? (
          <>
            {caption != null && <TableCaption>{caption}</TableCaption>}
            <TableHeader>
              <TableRow>
                {columns!.map((col) => (
                  <TableHead
                    key={col.key}
                    className={cn(
                      col.align != null && ALIGN_CLASS[col.align],
                      col.headerClassName,
                    )}
                  >
                    {col.header}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows!.length === 0 && emptyState != null ? (
                <TableRow>
                  <TableCell colSpan={columns!.length} className="text-center text-muted-foreground">
                    {emptyState}
                  </TableCell>
                </TableRow>
              ) : (
                rows!.map((row, rowIndex) => (
                  <TableRow key={row.id ?? rowIndex}>
                    {columns!.map((col) => (
                      <TableCell
                        key={col.key}
                        className={cn(
                          col.align != null && ALIGN_CLASS[col.align],
                          col.cellClassName,
                        )}
                      >
                        {col.cell != null
                          ? col.cell(row, rowIndex)
                          : (row[col.key] as React.ReactNode)}
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              )}
            </TableBody>
          </>
        ) : (
          children
        )}
      </table>
    </div>
  )
}

function TableHeader({ className, ...props }: React.ComponentProps<"thead">) {
  return (
    <thead
      data-slot="table-header"
      className={cn("[&_tr]:border-b", className)}
      {...props}
    />
  )
}

function TableBody({ className, ...props }: React.ComponentProps<"tbody">) {
  return (
    <tbody
      data-slot="table-body"
      className={cn("[&_tr:last-child]:border-0", className)}
      {...props}
    />
  )
}

function TableFooter({ className, ...props }: React.ComponentProps<"tfoot">) {
  return (
    <tfoot
      data-slot="table-footer"
      className={cn(
        "border-t bg-muted/50 font-medium [&>tr]:last:border-b-0",
        className
      )}
      {...props}
    />
  )
}

function TableRow({
  className,
  contrast = false,
  ...props
}: React.ComponentProps<"tr"> & {
  /** Use the text color for the row rule so it clears 3:1 on the page. */
  contrast?: boolean
}) {
  return (
    <tr
      data-slot="table-row"
      className={cn(
        "border-b transition-colors hover:bg-muted/50 has-aria-expanded:bg-muted/50 data-[state=selected]:bg-muted",
        contrast && "border-foreground/70",
        className
      )}
      {...props}
    />
  )
}

function TableHead({ className, ...props }: React.ComponentProps<"th">) {
  return (
    <th
      data-slot="table-head"
      className={cn(
        "h-10 px-3 text-left align-middle text-xs font-normal whitespace-nowrap text-muted-foreground [&:has([role=checkbox])]:pr-0",
        className
      )}
      {...props}
    />
  )
}

function TableCell({ className, ...props }: React.ComponentProps<"td">) {
  return (
    <td
      data-slot="table-cell"
      className={cn(
        "px-3 py-2 align-middle whitespace-nowrap [&:has([role=checkbox])]:pr-0",
        className
      )}
      {...props}
    />
  )
}

function TableCaption({
  className,
  ...props
}: React.ComponentProps<"caption">) {
  return (
    <caption
      data-slot="table-caption"
      className={cn("mt-4 text-body-sm text-muted-foreground", className)}
      {...props}
    />
  )
}

export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableCaption,
}
