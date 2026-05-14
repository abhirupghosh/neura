/**
 * Relationships tab. The repository contract does not yet expose a
 * direct "where is this component referenced" endpoint, so we present
 * the breadcrumb metadata that *is* on the row (category, tags,
 * component_path) plus a curated explainer of where references will
 * appear once the join layer ships.
 */
"use client";

import Link from "next/link";
import { ArrowRight, FileCode2, Tag } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { DSComponent } from "@/lib/design-system/types";

interface RelationshipsTabProps {
  component: DSComponent;
}

export function RelationshipsTab({ component }: RelationshipsTabProps) {
  const hasMeta =
    !!component.category || (component.tags?.length ?? 0) > 0 || !!component.component_path;

  return (
    <div
      className="flex flex-col gap-4"
      data-testid="inspector-tab-relationships"
    >
      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Where this lives
        </h3>
        {hasMeta ? (
          <ul className="flex flex-col gap-2 rounded-md border bg-background p-3 text-[13px]">
            {component.category ? (
              <li className="flex items-center gap-2">
                <Tag className="h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Category:</span>
                <Badge
                  variant="outline"
                  className="font-mono text-[10px] uppercase"
                >
                  {component.category}
                </Badge>
              </li>
            ) : null}
            {component.component_path ? (
              <li className="flex items-center gap-2">
                <FileCode2 className="h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Source path:</span>
                <code className="font-mono text-[11px]">
                  {component.component_path}
                </code>
              </li>
            ) : null}
            {component.tags && component.tags.length > 0 ? (
              <li className="flex items-start gap-2">
                <Tag className="mt-0.5 h-3.5 w-3.5 text-muted-foreground" />
                <span className="text-muted-foreground">Tags:</span>
                <span className="flex flex-wrap gap-1">
                  {component.tags.map((t) => (
                    <Badge
                      key={t}
                      variant="outline"
                      className="font-mono text-[10px]"
                    >
                      {t}
                    </Badge>
                  ))}
                </span>
              </li>
            ) : null}
          </ul>
        ) : (
          <p className="text-xs text-muted-foreground italic">
            No category, path, or tags recorded on this row.
          </p>
        )}
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Referenced by
        </h3>
        <div className="rounded-md border border-dashed bg-muted/30 p-3 text-sm">
          <p className="font-medium">Not yet referenced by any section.</p>
          <p className="mt-1 text-xs text-muted-foreground">
            When <code className="font-mono">section_components</code> rows
            populate, the parent sections, screens, and pages that include
            this component will appear here.
          </p>
        </div>
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Drill-throughs
        </h3>
        <ul className="flex flex-col gap-1">
          <li>
            <Link
              href={`/design-system/catalog?slug=${component.slug}`}
              className="group flex items-center justify-between rounded-md border bg-background px-3 py-2 text-[13px] hover:bg-muted/40"
            >
              <span>See in catalog</span>
              <ArrowRight className="h-3.5 w-3.5 text-muted-foreground group-hover:text-foreground" />
            </Link>
          </li>
          <li>
            <Link
              href={`/design-system/graph?focus=${component.slug}`}
              className="group flex items-center justify-between rounded-md border bg-background px-3 py-2 text-[13px] hover:bg-muted/40"
            >
              <span>Focus in graph</span>
              <ArrowRight className="h-3.5 w-3.5 text-muted-foreground group-hover:text-foreground" />
            </Link>
          </li>
        </ul>
      </section>
    </div>
  );
}
