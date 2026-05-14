"use client";

import Link from "next/link";
import { ArrowUpRight, FileCode2 } from "lucide-react";

import type { FamilyMeta } from "./family-constants";

interface TokenEmptyCardProps {
  meta: FamilyMeta;
}

/**
 * The "awaiting first token" placeholder rendered when `design_tokens`
 * carries no rows of a given family. Looks intentional, not broken — a
 * faded family icon at 40% opacity, a one-line caption, and a pointer to
 * the seed script that will populate it.
 *
 * We also surface the schema-doc anchor so designers can jump straight
 * to §1.1 of `design_system_schema_v2.md` from the placeholder.
 */
export function TokenEmptyCard({ meta }: TokenEmptyCardProps) {
  const Icon = meta.icon;
  return (
    <div
      data-testid={`empty-state-${meta.family}`}
      className="group relative flex flex-col gap-3 overflow-hidden rounded-lg border border-dashed bg-card/40 p-5 transition-colors hover:border-foreground/30"
    >
      <div className="pointer-events-none absolute -top-6 -right-6 opacity-[0.12]">
        <Icon className="h-24 w-24 text-foreground" aria-hidden />
      </div>

      <div className="flex items-center gap-2 text-[11px] uppercase tracking-wider text-muted-foreground">
        <span className="inline-flex items-center gap-1 rounded-full border bg-background px-2 py-0.5">
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-amber-500" />
          awaiting first token
        </span>
      </div>

      <div>
        <div className="font-mono text-sm font-medium leading-tight">
          {meta.family}.{meta.exampleName}
        </div>
        <p className="mt-2 max-w-md text-xs leading-relaxed text-muted-foreground">
          Once a row of family <code className="font-mono">{meta.family}</code>{" "}
          lands in <code className="font-mono">design_tokens</code>, this
          slot will render a {meta.label.toLowerCase()} preview. Cards adapt
          their visualisation to the family — swatches for color, ruled
          bars for spacing, animated dots for motion.
        </p>
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <FileCode2 className="h-3 w-3" aria-hidden />
          seeded from
        </span>
        <code className="rounded bg-muted px-1.5 py-0.5 font-mono">
          design-system-schema/scripts/seed/
        </code>
        <Link
          href="/design-system/docs"
          className="inline-flex items-center gap-1 text-foreground/80 hover:text-foreground hover:underline"
        >
          schema §1.1 <ArrowUpRight className="h-3 w-3" aria-hidden />
        </Link>
      </div>
    </div>
  );
}
