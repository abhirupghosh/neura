"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import {
  type ColumnDef,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
} from "@tanstack/react-table";

import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";

import { TableColumnHeader } from "./column-header";
import {
  MultiSelectColumnFilter,
  TextColumnFilter,
} from "./column-filter";
import { TablePagination } from "./pagination";
import { RowActions } from "./row-actions";
import { TableToolbar, type Density } from "./toolbar";
import { useToast } from "./toast";
import {
  CATEGORY_CHIP_CLASS,
  STATUS_BADGE_CLASS,
  relativeTime,
} from "./utils";
import type { ComponentRow, ComponentStatus } from "./types";

const COLUMN_LABELS: Record<string, string> = {
  slug: "Slug",
  name: "Name",
  category: "Category",
  status: "Status",
  version: "Version",
  tags: "Tags",
  canonical_thumbnail: "Thumbnail",
  updated_at: "Updated",
  created_by: "Created by",
  actions: "Actions",
};

const CATEGORY_OPTIONS = Object.keys(CATEGORY_CHIP_CLASS).map((c) => ({
  value: c,
  label: c,
}));

const STATUS_OPTIONS: { value: ComponentStatus; label: string }[] = [
  { value: "draft", label: "Draft" },
  { value: "in_review", label: "In review" },
  { value: "approved", label: "Approved" },
  { value: "deprecated", label: "Deprecated" },
];

export function ComponentsTable({ data }: { data: ComponentRow[] }) {
  const router = useRouter();
  const toast = useToast();
  const [globalFilter, setGlobalFilter] = React.useState("");
  const [density, setDensity] = React.useState<Density>("compact");

  const columns = React.useMemo<ColumnDef<ComponentRow>[]>(
    () => [
      {
        id: "slug",
        accessorKey: "slug",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="slug"
            label="Slug"
          />
        ),
        cell: ({ row }) => (
          <code
            className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs"
            data-testid={`cell-slug-${row.original.slug}`}
          >
            {row.original.slug}
          </code>
        ),
        filterFn: "includesString",
      },
      {
        id: "name",
        accessorKey: "name",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="name"
            label="Name"
          />
        ),
        cell: ({ row }) => (
          <span className="font-medium" data-testid={`cell-name-${row.original.slug}`}>
            {row.original.name}
          </span>
        ),
        filterFn: "includesString",
      },
      {
        id: "category",
        accessorKey: "category",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="category"
            label="Category"
          />
        ),
        cell: ({ row }) => {
          const c = row.original.category;
          return (
            <span
              className={cn(
                "inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium",
                CATEGORY_CHIP_CLASS[c] ?? "bg-muted text-muted-foreground"
              )}
              data-testid={`cell-category-${row.original.slug}`}
            >
              {c}
            </span>
          );
        },
        filterFn: (row, _col, value: string[]) =>
          !value?.length || value.includes(row.original.category),
      },
      {
        id: "status",
        accessorKey: "status",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="status"
            label="Status"
          />
        ),
        cell: ({ row }) => {
          const s = row.original.status;
          return (
            <Badge
              variant="outline"
              className={cn(STATUS_BADGE_CLASS[s])}
              data-testid={`cell-status-${row.original.slug}`}
            >
              {s.replace("_", " ")}
            </Badge>
          );
        },
        filterFn: (row, _col, value: string[]) =>
          !value?.length || value.includes(row.original.status),
      },
      {
        id: "version",
        accessorKey: "version",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="version"
            label="Version"
          />
        ),
        cell: ({ row }) => (
          <span className="font-mono text-xs text-muted-foreground">
            {row.original.version}
          </span>
        ),
        sortingFn: (a, b) => {
          const pa = a.original.version.split(".").map(Number);
          const pb = b.original.version.split(".").map(Number);
          for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
            if ((pa[i] ?? 0) !== (pb[i] ?? 0)) return (pa[i] ?? 0) - (pb[i] ?? 0);
          }
          return 0;
        },
      },
      {
        id: "tags",
        accessorKey: "tags",
        enableSorting: false,
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="tags"
            label="Tags"
            sortable={false}
          />
        ),
        cell: ({ row }) => (
          <div className="flex flex-wrap gap-1">
            {row.original.tags.map((t) => (
              <span
                key={t}
                className="rounded-sm bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground"
              >
                {t}
              </span>
            ))}
          </div>
        ),
        filterFn: (row, _col, value: string) =>
          !value ||
          row.original.tags.some((t) =>
            t.toLowerCase().includes(value.toLowerCase())
          ),
      },
      {
        id: "canonical_thumbnail",
        accessorFn: (r) => r.canonical_thumbnail_url ?? "",
        enableSorting: false,
        enableColumnFilter: false,
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="canonical_thumbnail"
            label="Thumb"
            sortable={false}
          />
        ),
        cell: ({ row }) => {
          const url = row.original.canonical_thumbnail_url;
          if (!url) {
            return (
              <span className="text-xs text-muted-foreground/60">—</span>
            );
          }
          return (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={url}
              alt={`Preview of ${row.original.name}`}
              className="h-7 w-12 rounded-sm border bg-muted object-cover"
            />
          );
        },
      },
      {
        id: "updated_at",
        accessorKey: "updated_at",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="updated_at"
            label="Updated"
          />
        ),
        cell: ({ row }) => (
          <span
            className="text-xs text-muted-foreground"
            title={row.original.updated_at}
          >
            {relativeTime(row.original.updated_at)}
          </span>
        ),
        sortingFn: (a, b) =>
          new Date(a.original.updated_at).getTime() -
          new Date(b.original.updated_at).getTime(),
      },
      {
        id: "created_by",
        accessorKey: "created_by",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="components"
            fieldKey="created_by"
            label="Created by"
          />
        ),
        cell: ({ row }) => (
          <span className="text-xs text-muted-foreground">
            {row.original.created_by}
          </span>
        ),
        filterFn: "includesString",
      },
      {
        id: "actions",
        enableSorting: false,
        enableColumnFilter: false,
        enableHiding: false,
        header: () => <span className="sr-only">Actions</span>,
        cell: ({ row }) => (
          <RowActions
            slug={row.original.slug}
            onToast={(m) => toast.show(m)}
          />
        ),
      },
    ],
    [toast]
  );

  const table = useReactTable({
    data,
    columns,
    initialState: { pagination: { pageSize: 50 } },
    state: { globalFilter },
    onGlobalFilterChange: setGlobalFilter,
    globalFilterFn: (row, _col, value: string) => {
      if (!value) return true;
      const q = value.toLowerCase();
      const r = row.original;
      return [
        r.slug,
        r.name,
        r.category,
        r.status,
        r.version,
        r.created_by,
        ...r.tags,
      ]
        .join(" ")
        .toLowerCase()
        .includes(q);
    },
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
  });

  const rowPad = density === "compact" ? "py-1.5" : "py-3";

  return (
    <div className="flex flex-col gap-2">
      <TableToolbar
        table={table}
        globalFilter={globalFilter}
        onGlobalFilterChange={setGlobalFilter}
        density={density}
        onDensityChange={setDensity}
        columnLabels={COLUMN_LABELS}
        onExportClick={() => toast.show("Export coming in v2.")}
      />

      <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/30 px-2 py-1.5 text-xs">
        <span className="text-muted-foreground">Filters:</span>
        <TextColumnFilter
          column={table.getColumn("slug")!}
          placeholder="Slug…"
        />
        <TextColumnFilter
          column={table.getColumn("name")!}
          placeholder="Name…"
        />
        <MultiSelectColumnFilter
          column={table.getColumn("category")!}
          options={CATEGORY_OPTIONS}
          label="Category"
        />
        <MultiSelectColumnFilter
          column={table.getColumn("status")!}
          options={STATUS_OPTIONS}
          label="Status"
        />
        <TextColumnFilter
          column={table.getColumn("tags")!}
          placeholder="Tag…"
        />
        <TextColumnFilter
          column={table.getColumn("created_by")!}
          placeholder="Created by…"
        />
      </div>

      <div
        className="overflow-hidden rounded-md border bg-card"
        data-testid="components-table"
      >
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((hg) => (
              <TableRow key={hg.id}>
                {hg.headers.map((h) => (
                  <TableHead key={h.id} className="border-b">
                    {h.isPlaceholder
                      ? null
                      : flexRender(h.column.columnDef.header, h.getContext())}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows.length ? (
              table.getRowModel().rows.map((row) => (
                <TableRow
                  key={row.id}
                  className="group cursor-pointer"
                  data-testid={`row-${row.original.slug}`}
                  onClick={() =>
                    router.push(`/design-system/inspector/${row.original.slug}`)
                  }
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell key={cell.id} className={rowPad}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell
                  colSpan={table.getVisibleLeafColumns().length}
                  className="py-12 text-center text-sm text-muted-foreground"
                >
                  No components match your filters.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <TablePagination table={table} />
      </div>
    </div>
  );
}
