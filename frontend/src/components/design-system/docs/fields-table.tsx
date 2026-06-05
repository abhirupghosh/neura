"use client";

/**
 * Collapsible fields table. Renders the parsed `SchemaField[]` from
 * `schema-docs.json` as a reference table — designer/agent-friendly
 * because it has the exact Postgres column name, the declared type, a
 * required indicator, any constraints, and the prose description in a
 * single dense grid.
 *
 * Clicking a field name copies the column name to the clipboard (per
 * the spec) — useful when an agent is writing a query and needs the
 * canonical column reference.
 */

import * as React from "react";
import { Check, ChevronRight, Copy, Lock, Table2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { SchemaField } from "@/lib/design-system/schema-docs";

interface FieldsTableProps {
  /** Postgres-style table name; used as the collapsible's id. */
  tableName: string;
  /** Parsed fields for the table. */
  fields: SchemaField[];
  /** Default open. We collapse by default to keep the page calm. */
  defaultOpen?: boolean;
}

export function FieldsTable({
  tableName,
  fields,
  defaultOpen = false,
}: FieldsTableProps) {
  const [open, setOpen] = React.useState(defaultOpen);
  const [copied, setCopied] = React.useState<string | null>(null);

  // Auto-close when the user navigates away to keep the page tidy.
  React.useEffect(() => {
    if (!copied) return;
    const t = window.setTimeout(() => setCopied(null), 1200);
    return () => window.clearTimeout(t);
  }, [copied]);

  if (fields.length === 0) {
    return null;
  }

  const handleCopy = async (name: string) => {
    try {
      await navigator.clipboard.writeText(name);
      setCopied(name);
    } catch {
      // Older browsers / non-secure contexts — silently fail.
    }
  };

  return (
    <div
      data-testid={`fields-table-${tableName}`}
      className="my-5 overflow-hidden rounded-xl border bg-card"
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={`fields-${tableName}`}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "flex w-full items-center justify-between gap-3 px-4 py-3 text-left",
          "transition-colors hover:bg-muted/40",
        )}
      >
        <span className="flex items-center gap-2 text-sm font-medium">
          <Table2 className="size-4 text-muted-foreground" aria-hidden />
          Fields ({fields.length})
          <span className="text-xs font-normal text-muted-foreground">
            ({tableName})
          </span>
        </span>
        <ChevronRight
          className={cn(
            "size-4 text-muted-foreground transition-transform",
            open && "rotate-90",
          )}
          aria-hidden
        />
      </button>

      {open ? (
        <div
          id={`fields-${tableName}`}
          className="overflow-x-auto border-t bg-background"
        >
          <table className="w-full border-collapse text-sm">
            <thead className="bg-muted/30 text-left">
              <tr className="border-b">
                <th className="px-3 py-2 font-medium text-muted-foreground">
                  Field
                </th>
                <th className="px-3 py-2 font-medium text-muted-foreground">
                  Type
                </th>
                <th className="px-3 py-2 font-medium text-muted-foreground">
                  Required
                </th>
                <th className="px-3 py-2 font-medium text-muted-foreground">
                  Constraints
                </th>
                <th className="px-3 py-2 font-medium text-muted-foreground">
                  Description
                </th>
              </tr>
            </thead>
            <tbody>
              {fields.map((f) => (
                <tr
                  key={f.field_name}
                  className="border-b align-top last:border-b-0 hover:bg-muted/20"
                >
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() => handleCopy(f.field_name)}
                      data-testid={`field-copy-${f.field_name}`}
                      title={`Copy "${f.field_name}"`}
                      className={cn(
                        "group inline-flex items-center gap-1.5 rounded font-mono text-[12.5px]",
                        "hover:text-primary",
                      )}
                    >
                      <span className="font-medium">{f.field_name}</span>
                      {copied === f.field_name ? (
                        <Check
                          className="size-3 text-surface-success-foreground"
                          aria-hidden
                        />
                      ) : (
                        <Copy
                          className="size-3 opacity-0 transition-opacity group-hover:opacity-60"
                          aria-hidden
                        />
                      )}
                    </button>
                  </td>
                  <td className="px-3 py-2 font-mono text-[12.5px] text-foreground/80">
                    {f.type}
                  </td>
                  <td className="px-3 py-2">
                    {f.required ? (
                      <Badge
                        variant="outline"
                        className="gap-1 border-surface-error-border bg-surface-error text-surface-error-foreground"
                      >
                        <Lock className="size-2.5" aria-hidden />
                        required
                      </Badge>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        optional
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {f.constraints.length > 0 ? (
                      <div className="flex flex-wrap gap-1">
                        {f.constraints.map((c) => (
                          <span
                            key={c}
                            className="rounded-md border bg-muted/50 px-1.5 py-0.5 text-[10.5px] font-medium text-muted-foreground"
                          >
                            {c}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <span className="text-xs text-muted-foreground">-</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-[13px] text-foreground/80">
                    {f.description || (
                      <span className="text-muted-foreground">-</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
