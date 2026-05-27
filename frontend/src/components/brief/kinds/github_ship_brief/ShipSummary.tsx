"use client";

import { GitMerge, GitPullRequest, Users } from "lucide-react";

import type { ShipSummaryBlock } from "@/types/automations";

import { registerBlock } from "../../registry";

/**
 * Hero card at the top of a GitHubShipBrief. Carries the headline the
 * agent wrote ("12 PRs merged across 3 repos") plus the deterministic
 * stat row underneath it. The stat row uses GitHub-y icons but stays
 * monochrome so the brief reads as documentation, not dashboard.
 */
export function ShipSummary({ block }: { block: ShipSummaryBlock }) {
  return (
    <article
      data-testid="ship-summary"
      className="rounded-lg border bg-card p-5 shadow-sm"
    >
      <h2 className="text-lg font-semibold leading-tight text-foreground">
        {block.headline}
      </h2>
      <p className="mt-1 text-xs text-muted-foreground">
        Window: last {block.window_hours}h
      </p>
      <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-sm text-foreground">
        <Stat icon={<GitPullRequest className="h-4 w-4" aria-hidden />} label="PRs">
          {block.pr_count}
        </Stat>
        <Stat icon={<GitMerge className="h-4 w-4" aria-hidden />} label="Repos">
          {block.repo_count}
        </Stat>
        <Stat icon={<Users className="h-4 w-4" aria-hidden />} label="Contributors">
          {block.contributor_count}
        </Stat>
      </dl>
    </article>
  );
}

function Stat({
  icon,
  label,
  children,
}: {
  icon: React.ReactNode;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-muted-foreground">{icon}</span>
      <dt className="sr-only">{label}</dt>
      <dd className="font-medium tabular-nums">{children}</dd>
      <span className="text-xs text-muted-foreground">{label.toLowerCase()}</span>
    </div>
  );
}

registerBlock<ShipSummaryBlock>(
  "github_ship_brief",
  1,
  "github_ship_brief.ship_summary",
  ShipSummary
);
