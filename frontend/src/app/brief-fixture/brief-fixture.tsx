"use client";

/**
 * Dev-only fixture page rendering the BriefBlockRegistry against a
 * canonical GitHubShipBrief payload. Used as the E2E screenshot
 * proof target for project 014. Mirrors the
 * source-pill-fixture/pr-companion-state-fixture pattern.
 */

import { Brief } from "@/components/brief/registry";
// Side-effect import: registers ShipSummary, PRCard, AuthorTally.
import "@/components/brief/kinds";
import type { StructuredBriefEnvelope } from "@/types/automations";

const FIXTURE_ENVELOPE: StructuredBriefEnvelope = {
  _kind: "structured_brief",
  kind: "github_ship_brief",
  kind_version: 1,
  brief: {
    blocks: [
      {
        type: "github_ship_brief.ship_summary",
        headline: "12 PRs merged across 3 repos in the last 24 hours",
        window_hours: 24,
        pr_count: 12,
        repo_count: 3,
        contributor_count: 7,
      },
      {
        type: "github_ship_brief.pr_card",
        repo: "abhirupghosh/neura",
        pr_number: 201,
        title: "feat(notion): replace upstream MCP with native Neura Notion toolset",
        author: "abhirupghosh",
        merged_at: "2026-05-27T07:00:00Z",
        additions: 1820,
        deletions: 644,
        summary_one_line:
          "Ships a first-party Notion toolset replacing the upstream MCP — cuts cold-start latency by ~40%.",
        notable: true,
      },
      {
        type: "github_ship_brief.pr_card",
        repo: "abhirupghosh/neura",
        pr_number: 202,
        title: "fix(tests): align mcp transport tests with new transport.py defaults",
        author: "abhirupghosh",
        merged_at: "2026-05-27T06:30:00Z",
        additions: 47,
        deletions: 31,
        summary_one_line: "Aligns mock expectations with the production transport defaults.",
        notable: false,
      },
      {
        type: "github_ship_brief.pr_card",
        repo: "abhirupghosh/neura",
        pr_number: 203,
        title: "ci: migrate runners from Devbox self-hosted to Blacksmith",
        author: "abhirupghosh",
        merged_at: "2026-05-27T05:45:00Z",
        additions: 132,
        deletions: 89,
        summary_one_line:
          "CI now runs on Blacksmith — ~2x faster pytest, no more self-host queue.",
        notable: true,
      },
      {
        type: "github_ship_brief.author_tally",
        rows: [
          { author: "abhirupghosh", pr_count: 8, additions: 2840, deletions: 1120 },
          { author: "claude-bot", pr_count: 3, additions: 612, deletions: 287 },
          { author: "devin-bot", pr_count: 1, additions: 94, deletions: 12 },
        ],
      },
    ],
  },
};

export function BriefFixture() {
  return (
    <div className="mx-auto max-w-3xl px-6 py-10">
      <h1 className="mb-2 text-lg font-semibold">Brief Fixture</h1>
      <p className="mb-6 text-sm text-muted-foreground">
        Dev-only fixture rendering the BriefBlockRegistry against a canonical{" "}
        <code>github_ship_brief</code> payload. Used as the E2E screenshot proof target for project
        014.
      </p>
      <Brief envelope={FIXTURE_ENVELOPE} kind="github_ship_brief" kindVersion={1} />
    </div>
  );
}
