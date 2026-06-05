/**
 * Slim Inspector sidebar — the second column on the Shotgun main-stage
 * route. Roughly 300px wide, shows just enough block context to keep
 * the variant grid honest:
 *
 * - Block name + slug (with copy affordance, like ``SlugHeader``).
 * - Status pill + version.
 * - Prose summary card (4 fields, line-clamped to 4 lines each).
 * - "Full Inspector ▾" disclosure — link out to the regular inspector
 *   route, so users that need the rest (tokens, code, refs, revisions)
 *   one click away without re-implementing the whole tab surface on
 *   the main-stage route.
 *
 * Intentionally read-only on this surface — full editing still happens
 * on ``/inspector/[slug]``. The CTA points there explicitly so the
 * two surfaces compose rather than fork.
 */
"use client";

import Link from "next/link";
import { useState } from "react";
import {
  ArrowLeft,
  Check,
  ChevronRight,
  Copy,
  ExternalLink,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";

interface SlimInspectorSidebarProps {
  component: DSComponent | null | undefined;
  slug: string;
}

const STATUS_TONES: Record<BlockStatus, string> = {
  approved: "bg-surface-success text-surface-success-foreground",
  proposed: "bg-surface-warning text-surface-warning-foreground",
  draft: "bg-muted text-muted-foreground",
  rejected: "bg-surface-error text-surface-error-foreground",
  deprecated: "bg-muted text-muted-foreground",
};

type ProseField = "when_used" | "how_behaves" | "interactions" | "information";

const PROSE_FIELDS: Array<{ key: ProseField; label: string }> = [
  { key: "when_used", label: "When used" },
  { key: "how_behaves", label: "How it behaves" },
  { key: "interactions", label: "Interactions" },
  { key: "information", label: "Information" },
];

const FULL_INSPECTOR_LINKS: Array<{ tab: string; label: string }> = [
  { tab: "tokens", label: "Tokens" },
  { tab: "code", label: "Code" },
  { tab: "relationships", label: "Relationships" },
  { tab: "revisions", label: "Revisions" },
  { tab: "prototypes", label: "Prototypes" },
];

export function SlimInspectorSidebar({
  component,
  slug,
}: SlimInspectorSidebarProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(slug);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard not available */
    }
  };

  return (
    <aside
      data-testid="shotgun-stage-sidebar"
      className="flex h-full min-h-0 flex-col gap-4 overflow-y-auto border-r bg-card/30 p-4"
    >
      {/* Back link — mirrors SlugHeader so muscle memory carries over. */}
      <Link
        href={`/design-system/inspector/${slug}`}
        data-testid="shotgun-stage-back-to-inspector"
        className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-3" />
        Back to Inspector
      </Link>

      <header className="flex flex-col gap-2">
        <h1
          className="text-base font-semibold leading-tight tracking-tight"
          data-testid="shotgun-stage-block-name"
        >
          {component?.name ?? slug}
        </h1>
        <div className="flex max-w-full items-center gap-1 self-start rounded-md border bg-muted/40 px-1.5 py-0.5">
          <code
            className="truncate font-mono text-[11px]"
            data-testid="shotgun-stage-slug"
          >
            {slug}
          </code>
          <button
            type="button"
            onClick={handleCopy}
            aria-label="Copy slug"
            data-testid="shotgun-stage-copy-slug"
            className="rounded p-0.5 text-muted-foreground hover:bg-background hover:text-foreground"
          >
            {copied ? (
              <Check className="size-3 text-surface-success-foreground" />
            ) : (
              <Copy className="size-3" />
            )}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {component?.status ? (
            <Badge
              data-testid="shotgun-stage-status"
              className={cn(
                "font-mono text-[10px] uppercase tracking-wider",
                STATUS_TONES[component.status],
              )}
            >
              {component.status}
            </Badge>
          ) : null}
          {component ? (
            <span
              className="font-mono text-[11px] text-muted-foreground"
              data-testid="shotgun-stage-version"
            >
              v{component.version}
            </span>
          ) : null}
          {component?.category ? (
            <Badge variant="outline" className="font-mono text-[10px]">
              {component.category}
            </Badge>
          ) : null}
        </div>
      </header>

      {/* Prose summary — read-only, line-clamped, mirrors the Inspector. */}
      <section
        data-testid="shotgun-stage-prose-summary"
        className="flex flex-col gap-3"
      >
        <h2 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
          Prose summary
        </h2>
        {PROSE_FIELDS.map(({ key, label }) => {
          const value = component
            ? ((component as unknown as Record<string, string | null>)[key] ??
              null)
            : null;
          return (
            <div
              key={key}
              data-testid={`shotgun-stage-prose-${key}`}
              className="flex flex-col gap-1"
            >
              <h3 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/70">
                {label}
              </h3>
              <p
                className={cn(
                  "text-[12px] leading-snug",
                  // line-clamp-4 is enabled by Tailwind v4 by default.
                  value ? "line-clamp-4" : "italic text-muted-foreground",
                )}
              >
                {value || "—"}
              </p>
            </div>
          );
        })}
      </section>

      <FullInspectorDisclosure slug={slug} />
    </aside>
  );
}

/**
 * "Full Inspector ▾" disclosure — collapsed accordion of the rest of
 * the Inspector tabs (tokens, code, relationships, revisions). To
 * keep the slim sidebar honest, this surface doesn't re-mount the full
 * tab content — it just lists the destinations and link-outs to the
 * normal Inspector route with the corresponding ``?tab=`` deep-link.
 */
function FullInspectorDisclosure({ slug }: { slug: string }) {
  const [open, setOpen] = useState(false);

  return (
    <section
      data-testid="shotgun-stage-full-inspector"
      data-open={open ? "true" : "false"}
      className="flex flex-col gap-2 border-t pt-3"
    >
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        data-testid="shotgun-stage-full-inspector-toggle"
        className="flex w-full items-center gap-1.5 text-left text-[11px] font-semibold uppercase tracking-wider text-muted-foreground hover:text-foreground"
      >
        <ChevronRight
          className={cn(
            "size-3 transition-transform",
            open && "rotate-90",
          )}
        />
        Full Inspector
      </button>
      {open ? (
        <ul className="flex flex-col gap-1 pl-4">
          {FULL_INSPECTOR_LINKS.map(({ tab, label }) => (
            <li key={tab}>
              <Link
                href={`/design-system/inspector/${slug}?tab=${tab}`}
                data-testid={`shotgun-stage-full-inspector-link-${tab}`}
                className="flex items-center justify-between gap-2 rounded px-1.5 py-1 text-[12px] hover:bg-muted"
              >
                <span>{label}</span>
                <ExternalLink className="size-3 text-muted-foreground" />
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
