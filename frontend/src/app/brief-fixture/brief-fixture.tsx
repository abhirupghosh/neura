"use client";

/**
 * Dev-only fixture page rendering the BriefBlockRegistry against three
 * canonical brief payloads (one per registered AutomationKind):
 *
 *   - github_ship_brief — fully rendered (Phase 2 block components)
 *   - meeting_brief    — backend kind shipped; frontend block components
 *     are a Phase 4b-frontend follow-up, so these render via the
 *     deploy-skew-safe FallbackBlock with the raw payload
 *   - notion_daily_digest — same: backend shipped, frontend deferred,
 *     renders via FallbackBlock
 *
 * Used as the consolidated E2E screenshot proof target after all four
 * project-014 phases land on main.
 */

import { Brief } from "@/components/brief/registry";
// Side-effect import: registers ShipSummary, PRCard, AuthorTally.
import "@/components/brief/kinds";
import type { StructuredBriefEnvelope } from "@/types/automations";

const GITHUB_SHIP_BRIEF: StructuredBriefEnvelope = {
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
        pr_number: 211,
        title: "feat(automations): NotionDailyDigest kind (NEURA-615 Phase 4c)",
        author: "abhirupghosh",
        merged_at: "2026-05-27T17:36:00Z",
        additions: 879,
        deletions: 0,
        summary_one_line:
          "Adds the org-wide Notion daily digest automation — workspace pages edited in the last 24h, grouped by database.",
        notable: true,
      },
      {
        type: "github_ship_brief.pr_card",
        repo: "abhirupghosh/neura",
        pr_number: 210,
        title: "feat(automations): fan-out resolver + MeetingBrief kind (NEURA-615 Phase 4b)",
        author: "abhirupghosh",
        merged_at: "2026-05-27T17:30:54Z",
        additions: 1812,
        deletions: 24,
        summary_one_line:
          "Tick endpoint spawns N child runs per fan-out automation; first fan-out kind ships.",
        notable: true,
      },
      {
        type: "github_ship_brief.pr_card",
        repo: "abhirupghosh/neura",
        pr_number: 209,
        title: "feat(frontend): automations management page (NEURA-614)",
        author: "abhirupghosh",
        merged_at: "2026-05-27T17:16:42Z",
        additions: 1456,
        deletions: 18,
        summary_one_line: "/automations list + detail + create + InputsForm against the kind's inputs_schema.",
        notable: false,
      },
      {
        type: "github_ship_brief.author_tally",
        rows: [
          { author: "abhirupghosh", pr_count: 8, additions: 4147, deletions: 42 },
          { author: "claude-bot", pr_count: 3, additions: 612, deletions: 287 },
          { author: "devin-bot", pr_count: 1, additions: 94, deletions: 12 },
        ],
      },
    ],
  },
};

const MEETING_BRIEF: StructuredBriefEnvelope = {
  _kind: "structured_brief",
  kind: "meeting_brief",
  kind_version: 1,
  brief: {
    blocks: [
      {
        type: "meeting_brief.summary",
        headline: "3 meetings yesterday — 2 decisions, 5 action items",
        meeting_count: 3,
        decision_count: 2,
        action_item_count: 5,
        window_hours: 24,
      },
      {
        type: "meeting_brief.meeting_card",
        notion_page_id: "fixture-mtg-1",
        title: "Product Sync — automations primitive go/no-go",
        started_at: "2026-05-26T16:00:00Z",
        attendees: ["@abhirup", "@sapna", "@devin", "@claude-bot"],
        one_line_summary: "Decision: ship Phases 1+2 this week, Phase 4 split into 4a/4b/4c.",
        your_mentions: 4,
      },
      {
        type: "meeting_brief.action_item",
        text: "Verify CodeQL Analyze env failure is truly pre-existing and document NEURA-562.",
        meeting_title: "Product Sync — automations primitive go/no-go",
        due: "2026-05-28T00:00:00Z",
        assigned_to_you: true,
      },
      {
        type: "meeting_brief.mention",
        meeting_title: "Product Sync — automations primitive go/no-go",
        quote: "Abhirup will own the slice into 4a/4b/4c so we can land each independently.",
        speaker: "Sapna",
      },
    ],
  },
};

const NOTION_DAILY_DIGEST: StructuredBriefEnvelope = {
  _kind: "structured_brief",
  kind: "notion_daily_digest",
  kind_version: 1,
  brief: {
    blocks: [
      {
        type: "notion_daily_digest.summary",
        headline: "27 pages edited across 5 databases in the last 24 hours",
        page_count: 27,
        database_count: 5,
        contributor_count: 4,
        window_hours: 24,
      },
      {
        type: "notion_daily_digest.page_card",
        notion_page_id: "fixture-page-1",
        title: "Project 014 — Automations primitive (spec)",
        database: "Engineering Specs",
        last_edited_by: "abhirup",
        last_edited_at: "2026-05-27T17:36:00Z",
        one_line_summary: "Locked Phase 4 slice; documented Notion-token + email-match decision.",
      },
      {
        type: "notion_daily_digest.page_card",
        notion_page_id: "fixture-page-2",
        title: "ADR-0019 — Run = Chat",
        database: "Decisions",
        last_edited_by: "abhirup",
        last_edited_at: "2026-05-27T09:24:30Z",
        one_line_summary: "Every AutomationRun is backed by a Chat row; tool calls persist as messages.",
      },
      {
        type: "notion_daily_digest.workspace_tally",
        rows: [
          { database: "Engineering Specs", page_count: 12 },
          { database: "Decisions", page_count: 6 },
          { database: "Product Meetings", page_count: 5 },
          { database: "Retrospectives", page_count: 3 },
          { database: "ADRs", page_count: 1 },
        ],
      },
    ],
  },
};

function Section({
  title,
  envelope,
}: {
  title: string;
  envelope: StructuredBriefEnvelope;
}) {
  return (
    <section className="mb-12">
      <h2 className="mb-1 text-base font-semibold">{title}</h2>
      <p className="mb-4 text-xs text-muted-foreground">
        kind <code>{envelope.kind}</code> · version {envelope.kind_version} ·{" "}
        {envelope.brief.blocks.length} block
        {envelope.brief.blocks.length === 1 ? "" : "s"}
      </p>
      <Brief envelope={envelope} kind={envelope.kind} kindVersion={envelope.kind_version} />
    </section>
  );
}

export function BriefFixture() {
  return (
    <div className="mx-auto max-w-3xl px-6 py-10">
      <h1 className="mb-2 text-lg font-semibold">Brief Fixture</h1>
      <p className="mb-8 text-sm text-muted-foreground">
        Dev-only fixture rendering the BriefBlockRegistry against canonical payloads for every
        registered AutomationKind. The github_ship_brief blocks have Phase 2 React renderers; the
        meeting_brief and notion_daily_digest blocks fall through to the deploy-skew-safe
        FallbackBlock until their Phase 4b/4c-frontend follow-ups land.
      </p>
      <Section title="GitHub ship brief (Phase 2 rich renderers)" envelope={GITHUB_SHIP_BRIEF} />
      <Section title="Meeting brief (fallback renderer — frontend deferred)" envelope={MEETING_BRIEF} />
      <Section
        title="Notion daily digest (fallback renderer — frontend deferred)"
        envelope={NOTION_DAILY_DIGEST}
      />
    </div>
  );
}
