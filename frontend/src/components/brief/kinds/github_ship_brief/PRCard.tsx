"use client";

import { Sparkles } from "lucide-react";

import type { PRCardBlock } from "@/types/automations";
import { cn } from "@/lib/utils";

import { registerBlock } from "../../registry";

/**
 * Per-PR card. ``notable=true`` gets a subtle primary-tinted ring so
 * the eye picks it out of a wall of cards without screaming. The
 * additions/deletions count uses semantic Tailwind colors that already
 * exist in the theme (no new tokens).
 *
 * We intentionally don't fetch the GitHub avatar — the backend block
 * payload doesn't carry an avatar URL today, and the spec says "no
 * extra API calls per card." A textual ``@author`` is enough.
 */
export function PRCard({ block }: { block: PRCardBlock }) {
  const mergedAt = new Date(block.merged_at);
  const mergedIso = mergedAt.toISOString();
  const mergedLabel = formatRelative(mergedAt);
  const repoHref = `https://github.com/${block.repo}/pull/${block.pr_number}`;

  return (
    <article
      data-testid="pr-card"
      data-notable={block.notable ? "true" : "false"}
      className={cn(
        "group rounded-lg border bg-card p-4 shadow-sm transition-colors",
        block.notable && "ring-1 ring-primary/40"
      )}
    >
      <header className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <code className="rounded bg-muted px-1.5 py-0.5 text-[11px] font-mono text-foreground">
              {block.repo}
            </code>
            <span aria-hidden>·</span>
            <a
              href={repoHref}
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-foreground hover:underline"
            >
              #{block.pr_number}
            </a>
          </div>
          <h3 className="mt-1 text-sm font-semibold leading-snug text-foreground">
            <a
              href={repoHref}
              target="_blank"
              rel="noopener noreferrer"
              className="hover:underline"
            >
              {block.title}
            </a>
          </h3>
        </div>
        {block.notable && (
          <span
            data-testid="pr-card-notable-badge"
            className="inline-flex shrink-0 items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary"
          >
            <Sparkles className="h-3 w-3" aria-hidden />
            Notable
          </span>
        )}
      </header>

      <p className="mt-2 text-sm leading-relaxed text-foreground">
        {block.summary_one_line}
      </p>

      <footer className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span>
          <span className="text-muted-foreground/80">by </span>
          <span className="font-medium text-foreground">@{block.author}</span>
        </span>
        <time dateTime={mergedIso} title={mergedAt.toLocaleString()}>
          merged {mergedLabel}
        </time>
        <span className="tabular-nums">
          <span className="text-emerald-600 dark:text-emerald-400">
            +{block.additions.toLocaleString()}
          </span>
          {" / "}
          <span className="text-rose-600 dark:text-rose-400">
            -{block.deletions.toLocaleString()}
          </span>
        </span>
      </footer>
    </article>
  );
}

function formatRelative(date: Date): string {
  const diffMs = Date.now() - date.getTime();
  const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
  if (diffHours < 1) {
    const diffMin = Math.max(1, Math.floor(diffMs / (1000 * 60)));
    return `${diffMin}m ago`;
  }
  if (diffHours < 24) return `${diffHours}h ago`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString();
}

registerBlock<PRCardBlock>(
  "github_ship_brief",
  1,
  "github_ship_brief.pr_card",
  PRCard
);
