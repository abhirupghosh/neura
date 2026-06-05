"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { SlidersHorizontal } from "lucide-react";
import {
  type ColumnDef,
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
import type { BlockStatus, Section } from "@/lib/design-system/types";

import { TableColumnHeader } from "./column-header";
import {
  MultiSelectColumnFilter,
  TextColumnFilter,
} from "./column-filter";
import { TablePagination } from "./pagination";
import { RowActions } from "./row-actions";
import { TableToolbar, type Density } from "./toolbar";
import { useToast } from "./toast";
import { relativeTime } from "./utils";

const SHELL_OPTIONS = [
  { value: "main", label: "main" },
  { value: "sidebar_left", label: "sidebar_left" },
  { value: "sidebar_right", label: "sidebar_right" },
  { value: "header", label: "header" },
  { value: "modal", label: "modal" },
];

const STATUS_OPTIONS: { value: BlockStatus; label: string }[] = [
  { value: "draft", label: "Draft" },
  { value: "proposed", label: "Proposed" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "deprecated", label: "Deprecated" },
];

const COLUMN_LABELS: Record<string, string> = {
  slug: "Slug",
  name: "Name",
  shell_area: "Shell area",
  parent_section_id: "Parent",
  status: "Status",
  version: "Version",
  updated_at: "Updated",
  created_by: "Created by",
};

export function SectionsTable({ data }: { data: Section[] }) {
  const router = useRouter();
  const toast = useToast();
  const [globalFilter, setGlobalFilter] = React.useState("");
  const [density, setDensity] = React.useState<Density>("compact");

  const columns = React.useMemo<ColumnDef<Section>[]>(
    () => [
      {
        id: "slug",
        accessorKey: "slug",
        header: ({ column }) => (
          <TableColumnHeader column={column} entity="sections" fieldKey="slug" label="Slug" />
        ),
        cell: ({ row }) => (
          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs">
            {row.original.slug}
          </code>
        ),
        filterFn: "includesString",
      },
      {
        id: "name",
        accessorKey: "name",
        header: ({ column }) => (
          <TableColumnHeader column={column} entity="sections" fieldKey="name" label="Name" />
        ),
        cell: ({ row }) => <span className="font-medium">{row.original.name}</span>,
        filterFn: "includesString",
      },
      {
        id: "shell_area",
        accessorFn: (r) => r.shell_area ?? "",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="sections"
            fieldKey="shell_area"
            label="Shell area"
          />
        ),
        cell: ({ row }) =>
          row.original.shell_area ? (
            <span className="inline-flex items-center rounded-md bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
              {row.original.shell_area}
            </span>
          ) : (
            <span className="text-xs text-muted-foreground/60">-</span>
          ),
        filterFn: (row, _col, value: string[]) =>
          !value?.length ||
          (row.original.shell_area != null && value.includes(row.original.shell_area)),
      },
      {
        id: "parent_section_id",
        accessorFn: (r) => r.parent_section_id ?? "",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="sections"
            fieldKey="parent_section_id"
            label="Parent"
          />
        ),
        cell: ({ row }) =>
          row.original.parent_section_id ? (
            <code className="font-mono text-xs text-muted-foreground">
              {row.original.parent_section_id}
            </code>
          ) : (
            <span className="text-xs text-muted-foreground/60">-</span>
          ),
      },
      {
        id: "status",
        accessorKey: "status",
        header: ({ column }) => (
          <TableColumnHeader column={column} entity="sections" fieldKey="status" label="Status" />
        ),
        cell: ({ row }) => (
          <StatusBadge status={row.original.status} />
        ),
        filterFn: (row, _col, value: string[]) =>
          !value?.length || value.includes(row.original.status),
      },
      {
        id: "version",
        accessorKey: "version",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="sections"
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
        id: "updated_at",
        accessorFn: (r) => r.updated_at ?? "",
        header: ({ column }) => (
          <TableColumnHeader
            column={column}
            entity="sections"
            fieldKey="updated_at"
            label="Updated"
          />
        ),
        cell: ({ row }) => (
          <span className="text-xs text-muted-foreground">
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
            entity="sections"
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
          <RowActions slug={row.original.slug} onToast={(m) => toast.show(m)} />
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
        r.shell_area ?? "",
        r.status,
        String(r.version),
        r.created_by ?? "",
        r.parent_section_id ?? "",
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
        <TextColumnFilter column={table.getColumn("slug")!} placeholder="Slug…" />
        <TextColumnFilter column={table.getColumn("name")!} placeholder="Name…" />
        <MultiSelectColumnFilter
          column={table.getColumn("shell_area")!}
          options={SHELL_OPTIONS}
          label="Shell area"
        />
        <MultiSelectColumnFilter
          column={table.getColumn("status")!}
          options={STATUS_OPTIONS}
          label="Status"
        />
        <TextColumnFilter
          column={table.getColumn("created_by")!}
          placeholder="Created by…"
        />
      </div>

      <div className="overflow-hidden rounded-md border bg-card" data-testid="sections-table">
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
                  className="p-0"
                >
                  <EmptyState
                    icon={SlidersHorizontal}
                    title="No sections match your filters"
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
    </div>
  );
}
