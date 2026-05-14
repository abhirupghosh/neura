/**
 * Tokens tab. The current schema doesn't expose per-component token
 * refs yet (no `component_tokens` table — only `section_tokens` and
 * satellite tables), so this lens shows a graceful empty state and
 * surfaces any token-shaped metadata stored on the component
 * (props_schema entries that look like tokens, tags that name token
 * families, etc.) as a best-effort hint.
 */
"use client";

import { Palette } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { DSComponent } from "@/lib/design-system/types";

interface TokensTabProps {
  component: DSComponent;
}

const TOKEN_HINT_TAGS = new Set([
  "color",
  "typography",
  "spacing",
  "radius",
  "shadow",
  "motion",
  "opacity",
  "z_index",
  "breakpoint",
  "icon",
]);

export function TokensTab({ component }: TokensTabProps) {
  const tokenHints = (component.tags ?? []).filter((t) =>
    TOKEN_HINT_TAGS.has(t),
  );

  return (
    <div
      className="flex flex-col gap-4"
      data-testid="inspector-tab-tokens"
    >
      <div className="rounded-md border border-dashed bg-muted/30 p-4">
        <div className="flex items-start gap-3">
          <div className="rounded-md bg-background p-2 ring-1 ring-border">
            <Palette className="h-4 w-4 text-muted-foreground" />
          </div>
          <div className="flex flex-col gap-1 text-sm">
            <p className="font-medium">No tokens linked yet</p>
            <p className="text-xs text-muted-foreground">
              The schema does not yet wire token references on a
              per-component row. Once <code className="font-mono">section_tokens</code>{" "}
              and per-block satellites are populated, the swatches will
              appear here grouped by family (color, typography, spacing,
              radius, shadow, motion).
            </p>
          </div>
        </div>
      </div>

      {tokenHints.length > 0 ? (
        <section className="flex flex-col gap-2">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
            Tag-inferred token families
          </h3>
          <div className="flex flex-wrap gap-1.5">
            {tokenHints.map((t) => (
              <Badge
                key={t}
                variant="outline"
                className="font-mono text-[10px]"
              >
                {t}
              </Badge>
            ))}
          </div>
          <p className="text-[11px] text-muted-foreground">
            These tags suggest token families this component touches.
            They&rsquo;re not yet wired to the canonical token rows.
          </p>
        </section>
      ) : null}
    </div>
  );
}
