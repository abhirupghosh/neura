"use client";

import { Database, GitBranch, Workflow } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { getTableDocs } from "@/lib/design-system/schema-docs";

/**
 * The "what fields will I capture" preview. Pulls the field lists for the
 * two new tables (action_sequences, sequence_steps) directly out of the
 * build-time-generated `schema-docs.json` so this card stays in sync with
 * the canonical schema doc as it evolves.
 *
 * Empty-state-friendly: if the docs JSON doesn't yet know the tables (an
 * older build), the card renders an inline note pointing at the schema doc
 * rather than crashing.
 */

interface SchemaFieldRowProps {
  name: string;
  type: string;
  required: boolean;
  description: string;
}

function SchemaFieldRow({ name, type, required, description }: SchemaFieldRowProps) {
  return (
    <li className="flex flex-col gap-0.5 rounded-md border border-transparent px-2 py-1.5 hover:border-border hover:bg-muted/30">
      <div className="flex flex-wrap items-baseline gap-2">
        <code className="font-mono text-xs font-medium text-foreground">{name}</code>
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
          {type}
        </span>
        {required ? (
          <Badge
            variant="outline"
            className="h-4 border-amber-500/30 px-1 text-[9px] font-medium text-amber-600 dark:text-amber-400"
          >
            required
          </Badge>
        ) : null}
      </div>
      {description ? (
        <p className="text-[11px] leading-snug text-muted-foreground">
          {/* description may contain inline markdown emphasis — strip the
              outer asterisks/backticks for a cleaner table feel. */}
          {description.replace(/[*_`]/g, "")}
        </p>
      ) : null}
    </li>
  );
}

export function SchemaPreviewCard() {
  const sequenceDocs = getTableDocs("action_sequences");
  const stepDocs = getTableDocs("sequence_steps");

  return (
    <Card data-testid="sequences-schema-preview" className="border-dashed">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="flex items-center gap-2 text-base font-medium">
            <Database className="h-4 w-4 text-primary" />
            Schema preview
          </CardTitle>
          <Badge variant="outline" className="text-[10px] uppercase tracking-wider">
            new in v2.1
          </Badge>
        </div>
        <CardDescription>
          The two tables a designer will be filling out, sourced directly from{" "}
          <code className="font-mono">design_system_schema_v2.md</code>.
        </CardDescription>
      </CardHeader>

      <CardContent className="grid gap-6 md:grid-cols-2">
        {/* action_sequences */}
        <div>
          <div className="mb-2 flex items-center gap-2">
            <GitBranch className="h-3.5 w-3.5 text-primary" />
            <h3 className="text-sm font-semibold">
              <code className="font-mono">action_sequences</code>
            </h3>
            {sequenceDocs?.section_number ? (
              <Badge variant="outline" className="text-[10px]">
                §{sequenceDocs.section_number}
              </Badge>
            ) : null}
          </div>
          <p className="mb-3 text-xs text-muted-foreground">
            One row per named user journey — the design-time blueprint.
          </p>
          {sequenceDocs && sequenceDocs.fields.length > 0 ? (
            <ul className="flex flex-col gap-0.5">
              {sequenceDocs.fields.slice(0, 7).map((f) => (
                <SchemaFieldRow
                  key={f.field_name}
                  name={f.field_name}
                  type={f.type}
                  required={f.required}
                  description={f.description}
                />
              ))}
            </ul>
          ) : (
            <p className="text-xs italic text-muted-foreground">
              Field details unavailable — rebuild{" "}
              <code className="font-mono">schema-docs.json</code>.
            </p>
          )}
        </div>

        {/* sequence_steps */}
        <div>
          <div className="mb-2 flex items-center gap-2">
            <Workflow className="h-3.5 w-3.5 text-primary" />
            <h3 className="text-sm font-semibold">
              <code className="font-mono">sequence_steps</code>
            </h3>
            {stepDocs?.section_number ? (
              <Badge variant="outline" className="text-[10px]">
                §{stepDocs.section_number}
              </Badge>
            ) : null}
          </div>
          <p className="mb-3 text-xs text-muted-foreground">
            One row per node in a journey&apos;s branching tree.
          </p>
          {stepDocs && stepDocs.fields.length > 0 ? (
            <ul className="flex flex-col gap-0.5">
              {stepDocs.fields.slice(0, 7).map((f) => (
                <SchemaFieldRow
                  key={f.field_name}
                  name={f.field_name}
                  type={f.type}
                  required={f.required}
                  description={f.description}
                />
              ))}
            </ul>
          ) : (
            <p className="text-xs italic text-muted-foreground">
              Field details unavailable — rebuild{" "}
              <code className="font-mono">schema-docs.json</code>.
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
