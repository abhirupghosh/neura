"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { SlidersHorizontal } from "lucide-react";
import {
  type ColumnDef,
  type Table as ReactTable,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
} from "@tanstack/react-table";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { EmptyState } from "@/components/ui/empty-state";
import { StatusBadge } from "@/components/ui/status-badge";
import { cn } from "@/lib/utils";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";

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
  relativeTime,
} from "./utils";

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

const STATUS_OPTIONS: { value: BlockStatus; label: string }[] = [
  { value: "draft", label: "Draft" },
  { value: "proposed", label: "Proposed" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "deprecated", label: "Deprecated" },
];

export function ComponentsTable({ data }: { data: DSComponent[] }) {
  const router = useRouter();
  const toast = useToast();
  const [globalFilter, setGlobalFilter] = React.useState("");
  const [density, setDensity] = React.useState<Density>("compact");

  // Derive the Category filter options from the live data so the dropdown
  // tracks whatever values the backend actually emits (not a hardcoded list).
  const categoryOptions = React.useMemo(() => {
    const set = new Set<string>();
    for (const c of data) {
      if (c.category) set.add(c.category);
    }
    return Array.from(set)
      .sort()
      .map((value) => ({ value, label: value.replace(/_/g, " ") }));
  }, [data]);

  const columns = React.useMemo<ColumnDef<DSComponent>[]>(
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
        accessorFn: (r) => r.category ?? "",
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
          if (!c) {
            return (
              <span className="text-xs text-muted-foreground/60">-</span>
            );
          }
          return (
            <span
              className={cn(
                "inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium",
                CATEGORY_CHIP_CLASS[c] ?? "bg-muted text-muted-foreground"
              )}
              data-testid={`cell-category-${row.original.slug}`}
            >
              {c.replace(/_/g, " ")}
            </span>
          );
        },
        filterFn: (row, _col, value: string[]) =>
          !value?.length || (row.original.category != null && value.includes(row.original.category)),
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
            <StatusBadge
              status={s}
              data-testid={`cell-status-${row.original.slug}`}
            />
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
        sortingFn: (a, b) => a.original.version - b.original.version,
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
        accessorFn: (r) => r.canonical_prototype_id ?? "",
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
          // The bare component endpoint doesn't include a denormalised
          // thumbnail URL; render a placeholder when a prototype is linked,
          // and an em-dash when not. The `ComponentFull` view (Inspector
          // lens) is responsible for the real image.
          const hasProto = !!row.original.canonical_prototype_id;
          if (!hasProto) {
            return (
              <span className="text-xs text-muted-foreground/60">-</span>
            );
          }
          return (
            <span
              className="inline-flex h-7 w-12 items-center justify-center rounded-sm border bg-muted/60 text-[10px] text-muted-foreground"
              aria-label={`Prototype linked for ${row.original.name}`}
            >
              proto
            </span>
          );
        },
      },
      {
        id: "updated_at",
        accessorFn: (r) => r.updated_at ?? "",
        // NEURA-533 item 12: cap UPDATED at ~120px so it doesn't grow with
        // long ISO timestamps and squeeze the action column off-screen.
        size: 120,
        minSize: 96,
        maxSize: 144,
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
            className="block truncate text-xs text-muted-foreground"
            title={row.original.updated_at ?? ""}
          >
            {relativeTime(row.original.updated_at)}
          </span>
        ),
        sortingFn: (a, b) =>
          new Date(a.original.updated_at ?? 0).getTime() -
          new Date(b.original.updated_at ?? 0).getTime(),
      },
      {
        id: "created_by",
        accessorFn: (r) => r.created_by ?? "",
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
            {row.original.created_by ?? "Not set"}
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
        r.category ?? "",
        r.status,
        String(r.version),
        r.created_by ?? "",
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

      <ComponentsFilterBar table={table} categoryOptions={categoryOptions} />

      <ComponentsTableGrid table={table} rowPad={rowPad} onRowClick={(slug) => router.push(`/design-system/inspector/${slug}`)} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// ComponentsFilterBar — the column-filter strip below the toolbar
// ---------------------------------------------------------------------------

interface ComponentsFilterBarProps {
  table: ReactTable<DSComponent>;
  categoryOptions: { value: string; label: string }[];
}

function ComponentsFilterBar({ table, categoryOptions }: ComponentsFilterBarProps) {
  return (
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
        options={categoryOptions}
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
  );
}

// ---------------------------------------------------------------------------
// ComponentsTableGrid — the bordered table + pagination block
// ---------------------------------------------------------------------------

interface ComponentsTableGridProps {
  table: ReactTable<DSComponent>;
  rowPad: string;
  onRowClick: (slug: string) => void;
}

function ComponentsTableGrid({ table, rowPad, onRowClick }: ComponentsTableGridProps) {
  return (
    <div
      className="overflow-hidden rounded-md border bg-card"
      data-testid="components-table"
    >
      <Table>
        <TableHeader>
          {table.getHeaderGroups().map((hg) => (
            <TableRow key={hg.id}>
              {hg.headers.map((h) => {
                // NEURA-533 item 12: honour per-column `size` so capped
                // columns (e.g. `updated_at`) don't grow to fill leftover
                // space. `columnDef.size` defaults to 150; we apply it
                // as both width and max-width so the column actually
                // shrinks when there's overflow pressure.
                const sized = h.column.columnDef.size;
                const maxSize = h.column.columnDef.maxSize;
                const widthStyle =
                  sized && sized !== 150
                    ? {
                        width: `${sized}px`,
                        maxWidth: `${maxSize ?? sized}px`,
                      }
                    : undefined;
                return (
                  <TableHead
                    key={h.id}
                    className="border-b"
                    style={widthStyle}
                  >
                    {h.isPlaceholder
                      ? null
                      : flexRender(h.column.columnDef.header, h.getContext())}
                  </TableHead>
                );
              })}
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
                onClick={() => onRowClick(row.original.slug)}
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
                className="p-0"
              >
                <EmptyState
                  icon={SlidersHorizontal}
                  title="No components match your filters"
                  description="Try adjusting or clearing the active filters."
                  variant="bare"
                />
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
      <TablePagination table={table} />
    </div>
  );
}
