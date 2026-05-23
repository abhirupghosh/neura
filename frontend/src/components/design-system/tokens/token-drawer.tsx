"use client";

import { Component as ComponentIcon, Link2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import type { Token } from "@/lib/design-system/types";

import type { FamilyMeta } from "./family-constants";
import { TokenPreview } from "./token-renderers";

interface TokenDrawerProps {
  token: Token | null;
  meta: FamilyMeta | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * Detail drawer surfaced when a token card is clicked. Shows the
 * family-specific preview at the top, raw JSON value, metadata, and the
 * "used in components" usages pane.
 *
 * Today every token's usages list is empty — `block_states.tokens` and
 * `components.tokens` won't reference a token until the seed scripts in
 * `design-system-schema/scripts/seed/` land rows. The pane is rendered
 * even when empty so designers learn what to expect.
 */
export function TokenDrawer({
  token,
  meta,
  open,
  onOpenChange,
}: TokenDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="w-full overflow-y-auto sm:max-w-lg"
        data-testid="token-drawer"
      >
        {token && meta ? (
          <>
            <SheetHeader className="border-b">
              <div className="flex items-center gap-2 text-[11px] uppercase tracking-wider text-muted-foreground">
                <meta.icon className="h-3 w-3" aria-hidden />
                {meta.label}
                <span className="text-muted-foreground/40">·</span>
                <Badge
                  variant="outline"
                  className="px-1.5 py-0 text-[10px] uppercase"
                >
                  {token.status}
                </Badge>
                <span className="text-muted-foreground/40">·</span>
                <span className="font-mono">v{token.version}</span>
              </div>
              <SheetTitle className="font-mono text-base">
                {token.family}.{token.name}
              </SheetTitle>
              {token.description ? (
                <SheetDescription>{token.description}</SheetDescription>
              ) : (
                <SheetDescription>
                  No description on this row. {meta.blurb}
                </SheetDescription>
              )}
            </SheetHeader>

            <div className="flex flex-col gap-6 p-4">
              <section>
                <SectionLabel>Preview</SectionLabel>
                <div className="mt-2">
                  <TokenPreview token={token} size="md" />
                </div>
              </section>

              <section>
                <SectionLabel>Value JSON</SectionLabel>
                <pre className="mt-2 max-h-64 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-[11px] leading-relaxed">
                  <code>{JSON.stringify(token.value, null, 2)}</code>
                </pre>
              </section>

              {token.usage_notes ? (
                <section>
                  <SectionLabel>Usage notes</SectionLabel>
                  <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
                    {token.usage_notes}
                  </p>
                </section>
              ) : null}

              <section>
                <SectionLabel>What this family stores</SectionLabel>
                <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
                  {meta.longBlurb}
                </p>
              </section>

              <section>
                <SectionLabel>Used in components</SectionLabel>
                <div className="mt-2 flex flex-col items-start gap-2 rounded-md border border-dashed bg-muted/30 p-3">
                  <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                    <ComponentIcon className="h-3 w-3" aria-hidden />
                    <span>0 references today</span>
                  </div>
                  <p className="text-[11px] leading-relaxed text-muted-foreground">
                    Component usages populate from{" "}
                    <code className="font-mono">block_states.tokens</code> once
                    sections and components reference this row. Until then,
                    this token is library-only.
                  </p>
                </div>
              </section>

              <section>
                <SectionLabel>Metadata</SectionLabel>
                <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px]">
                  <Meta label="row id">
                    <code className="font-mono">{token.id.slice(0, 8)}…</code>
                  </Meta>
                  <Meta label="version">v{token.version}</Meta>
                  <Meta label="created">
                    {token.created_at
                      ? new Date(token.created_at).toLocaleString()
                      : "—"}
                  </Meta>
                  <Meta label="updated">
                    {token.updated_at
                      ? new Date(token.updated_at).toLocaleString()
                      : "—"}
                  </Meta>
                  {token.alias_of ? (
                    <Meta label="alias of">
                      <span className="inline-flex items-center gap-1 font-mono">
                        <Link2 className="h-3 w-3" aria-hidden />
                        {token.alias_of.slice(0, 8)}…
                      </span>
                    </Meta>
                  ) : null}
                </dl>
              </section>
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

function SectionLabel({ children }: { children: React.ReactNode }) {
  return (
    <h3 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
      {children}
    </h3>
  );
}

function Meta({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col">
      <dt className="text-[10px] uppercase tracking-wider text-muted-foreground/70">
        {label}
      </dt>
      <dd className="text-foreground/90">{children}</dd>
    </div>
  );
}
