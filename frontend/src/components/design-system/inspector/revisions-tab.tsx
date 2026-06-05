/**
 * Revisions tab — vertical timeline. The component_full materialized
 * view exposes revisions but the current join shape disagrees with
 * the pydantic ComponentFull model, so we render the per-component
 * row's `version` / `created_at` / `updated_at` as a two-event
 * timeline and surface the empty state for the dedicated revisions
 * table.
 */
"use client";

import { Calendar, Sparkles } from "lucide-react";

import type { DSComponent } from "@/lib/design-system/types";

interface RevisionsTabProps {
  component: DSComponent;
}

function formatStamp(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

export function RevisionsTab({ component }: RevisionsTabProps) {
  const created = component.created_at;
  const updated = component.updated_at;
  const wasUpdated =
    !!created && !!updated && new Date(updated).getTime() - new Date(created).getTime() > 5_000;

  return (
    <div className="flex flex-col gap-4" data-testid="inspector-tab-revisions">
      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Row activity
        </h3>
        <ol className="relative ml-2 flex flex-col gap-3 border-l pl-4">
          <li className="relative">
            <span
              aria-hidden
              className="absolute -left-[1.34rem] top-1 grid size-3 place-items-center rounded-full bg-surface-success-foreground ring-2 ring-card"
            />
            <div className="flex flex-wrap items-baseline gap-1.5">
              <span className="text-[13px] font-medium">Created</span>
              <span className="font-mono text-[11px] text-muted-foreground">
                v{component.version}
              </span>
              <span className="ml-auto text-[11px] text-muted-foreground">
                {formatStamp(created)}
              </span>
            </div>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              by{" "}
              <span className="font-mono">
                {component.created_by ?? "unknown"}
              </span>{" "}
              · status{" "}
              <span className="font-mono uppercase">
                {component.status}
              </span>
            </p>
          </li>
          {wasUpdated ? (
            <li className="relative">
              <span
                aria-hidden
                className="absolute -left-[1.34rem] top-1 grid size-3 place-items-center rounded-full bg-surface-warning-foreground ring-2 ring-card"
              />
              <div className="flex flex-wrap items-baseline gap-1.5">
                <span className="text-[13px] font-medium">
                  Last touched
                </span>
                <span className="ml-auto text-[11px] text-muted-foreground">
                  {formatStamp(updated)}
                </span>
              </div>
              <p className="mt-0.5 text-[11px] text-muted-foreground">
                Row updated_at advanced. The dedicated{" "}
                <code className="font-mono">revisions</code> table will
                expose field-level provenance.
              </p>
            </li>
          ) : null}
        </ol>
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Revision history
        </h3>
        <div className="flex items-start gap-3 rounded-md border border-dashed bg-muted/30 p-3 text-sm">
          <div className="rounded-md bg-background p-2 ring-1 ring-border">
            <Sparkles className="size-4 text-muted-foreground" />
          </div>
          <div className="flex flex-col gap-1">
            <p className="font-medium">No revisions recorded yet.</p>
            <p className="text-xs text-muted-foreground">
              Once the <code className="font-mono">revisions</code> table
              starts logging status transitions and prose-field diffs,
              they appear here as a vertical timeline.
            </p>
            <p className="mt-1 flex items-center gap-1 text-[11px] text-muted-foreground">
              <Calendar className="size-3" />
              UTC stamps. Author = Better Auth user id or agent name.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
}
