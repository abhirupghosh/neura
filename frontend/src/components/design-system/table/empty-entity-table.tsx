"use client";

import * as React from "react";
import Link from "next/link";
import { Inbox } from "lucide-react";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { HelpCircle } from "lucide-react";

import { fieldDoc } from "./schema-docs";
import type { EntityKind } from "./types";

const COLUMNS_BY_ENTITY: Record<EntityKind, string[]> = {
  components: [],
  sections: [],
  screens: ["slug", "name", "status", "updated_at", "created_by"],
  pages: ["slug", "name", "status", "updated_at", "created_by"],
  flows: ["slug", "name", "status", "updated_at", "created_by"],
  sequences: ["slug", "name", "status", "updated_at", "created_by"],
  tokens: ["family", "slug", "name", "value", "status", "updated_at"],
};

interface Props {
  entity: EntityKind;
  hint?: React.ReactNode;
}

export function EmptyEntityTable({ entity, hint }: Props) {
  const cols = COLUMNS_BY_ENTITY[entity];
  return (
    <div
      className="overflow-hidden rounded-md border bg-card"
      data-testid={`empty-table-${entity}`}
    >
      <Table>
        <TableHeader>
          <TableRow>
            {cols.map((c) => {
              const doc = fieldDoc(entity, c);
              return (
                <TableHead key={c} className="border-b">
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                      {doc?.label ?? c}
                    </span>
                    {doc ? (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <button
                            type="button"
                            className="text-muted-foreground/60 hover:text-foreground"
                            aria-label={`What is ${doc.label}?`}
                          >
                            <HelpCircle className="size-3" aria-hidden />
                          </button>
                        </TooltipTrigger>
                        <TooltipContent className="max-w-xs" side="top">
                          <div className="space-y-1">
                            <div className="font-medium">{doc.label}</div>
                            <p className="text-xs opacity-80">
                              {doc.description}
                            </p>
                          </div>
                        </TooltipContent>
                      </Tooltip>
                    ) : null}
                  </div>
                </TableHead>
              );
            })}
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell
              colSpan={cols.length}
              className="py-16 text-center"
              data-testid={`empty-row-${entity}`}
            >
              <div className="mx-auto flex max-w-md flex-col items-center gap-2">
                <span className="flex size-9 items-center justify-center rounded-full bg-muted text-muted-foreground">
                  <Inbox className="size-4" aria-hidden />
                </span>
                <div className="text-sm font-medium">No rows yet.</div>
                <div className="text-xs text-muted-foreground">
                  {hint ?? (
                    <>
                      Once {entity} are authored in the design-system schema
                      they will appear here.
                    </>
                  )}
                </div>
                {entity === "sequences" ? (
                  <Link
                    href="/design-system/brief/sequences"
                    className="text-xs font-medium text-primary underline-offset-4 hover:underline"
                  >
                    Read the seed brief →
                  </Link>
                ) : null}
              </div>
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
  );
}
