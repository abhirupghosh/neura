"use client";

import {
  PrCompanionLoading,
  PrCompanionSurface,
} from "@/components/pr-companion/pr-companion-page";
import type {
  PrCompanion,
  PrCompanionReadinessStatus,
  PrCompanionTestMedia,
} from "@/lib/types";

// Storybook is not configured in this repo. This route is the durable
// Storybook-equivalent state matrix for the PR Companion until Storybook exists.

const source = {
  id: "github-pr-state-fixture",
  source_system: "github",
  source_label: "github",
  metadata: "PR Companion fixture",
  timestamp: "2026-05-10T20:00:00.000Z",
  excerpt: "Fixture evidence for PR Companion state matrix coverage.",
  source_url: "https://github.example.com/abhirupghosh/neura/pull/287",
  confidence: 0.96,
  status: "default" as const,
};

const passingTestMedia: PrCompanionTestMedia[] = [
  {
    id: "browser-png-passed",
    title: "Browser E2E Screenshot",
    status: "passed",
    caption: "Browser test passed.",
    media_url: "https://media.example.com/pr-287-passed.png",
    content_type: "image/png",
    media_kind: "image",
    greptile_score: 4.6,
    sources: [source],
  },
];

const failedTestMedia: PrCompanionTestMedia[] = [
  {
    id: "browser-webm-failed",
    title: "Browser E2E WebM",
    status: "failed",
    caption: "Test failed at step 4 of 7.",
    media_url: "https://media.example.com/pr-287-failed.webm",
    content_type: "video/webm",
    media_kind: "video",
    greptile_score: 2.7,
    sources: [source],
  },
];

const pendingTestMedia: PrCompanionTestMedia[] = [
  {
    id: "browser-mp4-pending",
    title: "Browser E2E MP4",
    status: "pending",
    caption: "Browser test has not completed yet.",
    media_url: null,
    greptile_score: null,
    sources: [source],
  },
];

type StateVariant =
  | {
      id: string;
      title: string;
      loading: true;
    }
  | {
      id: string;
      title: string;
      companion: PrCompanion;
      loading?: false;
    };

const variants: StateVariant[] = [
  {
    id: "loading",
    title: "Loading",
    loading: true,
  },
  {
    id: "ready",
    title: "Ready",
    companion: makeCompanion({
      number: 301,
      readinessStatus: "ready",
      readinessTitle: "Ready to merge",
      approvals: 2,
      testMedia: passingTestMedia,
    }),
  },
  {
    id: "approved-with-comments",
    title: "Approved with comments",
    companion: makeCompanion({
      number: 302,
      readinessStatus: "approved_with_comments",
      readinessTitle: "Approved with comments",
      approvals: 1,
      blockers: ["Non-blocking review comments remain"],
      testMedia: passingTestMedia,
    }),
  },
  {
    id: "awaiting-approval",
    title: "Awaiting approval",
    companion: makeCompanion({
      number: 303,
      readinessStatus: "awaiting_approval",
      readinessTitle: "Awaiting approvals",
      blockers: ["Needs 1 more approval"],
      testMedia: pendingTestMedia,
    }),
  },
  {
    id: "not-ready",
    title: "Not ready",
    companion: makeCompanion({
      number: 304,
      readinessStatus: "not_ready",
      readinessTitle: "Not ready to merge",
      blockers: [
        "Greptile critical issues",
        "Browser test failed step 4 of 7",
        "No Linear ticket linked",
      ],
      linkedWork: [],
      testMedia: failedTestMedia,
    }),
  },
  {
    id: "blocked",
    title: "Blocked",
    companion: makeCompanion({
      number: 305,
      readinessStatus: "blocked",
      readinessTitle: "Blocked",
      blockers: ["Security review is blocking merge"],
      testMedia: passingTestMedia,
    }),
  },
  {
    id: "merged",
    title: "Merged",
    companion: makeCompanion({
      number: 306,
      prState: "merged",
      readinessStatus: "ready",
      readinessTitle: "PR merged",
      approvals: 2,
      testMedia: passingTestMedia,
    }),
  },
  {
    id: "closed",
    title: "Closed without merge",
    companion: makeCompanion({
      number: 307,
      prState: "closed",
      readinessStatus: "blocked",
      readinessTitle: "PR closed without merge",
      blockers: ["Closed without merge"],
      testMedia: passingTestMedia,
    }),
  },
  {
    id: "draft",
    title: "Draft",
    companion: makeCompanion({
      number: 308,
      prState: "draft",
      readinessStatus: "not_ready",
      readinessTitle: "Draft PR",
      blockers: ["PR is marked as draft"],
      testMedia: pendingTestMedia,
    }),
  },
  {
    id: "conflicts",
    title: "Conflicts",
    companion: makeCompanion({
      number: 309,
      readinessStatus: "blocked",
      readinessTitle: "Merge conflicts",
      blockers: ["GitHub reports merge conflicts"],
      mergeConflicts: true,
      testMedia: passingTestMedia,
    }),
  },
  {
    id: "empty-greptile",
    title: "No automated review",
    companion: makeCompanion({
      number: 310,
      readinessStatus: "awaiting_approval",
      readinessTitle: "Awaiting approvals",
      blockers: ["No automated review yet"],
      testMedia: pendingTestMedia,
    }),
  },
  {
    id: "no-discussions",
    title: "No discussion meetings",
    companion: makeCompanion({
      number: 311,
      readinessStatus: "ready",
      readinessTitle: "Ready to merge",
      discussions: [],
      testMedia: passingTestMedia,
    }),
  },
];

export function PrCompanionStateFixture() {
  return (
    <main
      data-testid="pr-companion-state-fixture"
      className="min-h-screen bg-background px-8 py-6 text-foreground"
    >
      <div className="mx-auto max-w-[1540px] space-y-8">
        <header className="border-b pb-4">
          <h1 className="text-xl font-semibold">PR Companion state matrix</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Fixture-backed coverage for rev 7 PR Companion states until Storybook is configured.
          </p>
        </header>
        {variants.map((variant) => (
          <section
            key={variant.id}
            data-testid={`pr-companion-state-${variant.id}`}
            aria-labelledby={`pr-companion-state-${variant.id}-heading`}
            className="space-y-3 border-b pb-8"
          >
            <h2
              id={`pr-companion-state-${variant.id}-heading`}
              className="text-sm font-semibold uppercase text-muted-foreground"
            >
              {variant.title}
            </h2>
            {variant.loading ? (
              <PrCompanionLoading prNumber="287" />
            ) : (
              <PrCompanionSurface companion={variant.companion} />
            )}
          </section>
        ))}
      </div>
    </main>
  );
}

function makeCompanion({
  number,
  prState = "open",
  readinessStatus,
  readinessTitle,
  blockers = [],
  approvals = 0,
  changesRequested = 0,
  mergeConflicts = false,
  linkedWork,
  testMedia,
  discussions,
}: {
  number: number;
  prState?: string;
  readinessStatus: PrCompanionReadinessStatus;
  readinessTitle: string;
  blockers?: string[];
  approvals?: number;
  changesRequested?: number;
  mergeConflicts?: boolean;
  linkedWork?: PrCompanion["linked_work"];
  testMedia: PrCompanionTestMedia[];
  discussions?: PrCompanion["discussed_in"];
}): PrCompanion {
  return {
    number,
    title: "Add identity resolver",
    repository: "abhirupghosh/neura",
    author: "Sapna G",
    state: prState,
    base_branch: "main",
    head_branch: "feat/identity-resolver",
    opened_at: "2026-05-10T19:00:00.000Z",
    updated_at: "2026-05-10T20:00:00.000Z",
    commit_count: 12,
    github_url: "https://github.example.com/abhirupghosh/neura/pull/287",
    readiness: {
      status: readinessStatus,
      title: readinessTitle,
      blockers,
      approvals,
      changes_requested: changesRequested,
      merge_conflicts: mergeConflicts,
      greptile_score: testMedia.find((item) => typeof item.greptile_score === "number")
        ?.greptile_score ?? null,
      browser_test_status: testMedia[0]?.status ?? null,
    },
    evidence_timeline: [
      {
        id: `opened-${number}`,
        occurred_at: "2026-05-10T19:00:00.000Z",
        title: "PR opened",
        description: "Sapna G opened this PR against main.",
        source,
      },
    ],
    linked_work:
      linkedWork ?? [
        {
          id: `linear-${number}`,
          title: "NEURA-287 Identity resolver",
          description: "Linear ticket linked to the PR.",
          status: "linked",
          url: "https://linear.example.com/platform/issue/NEURA-287",
          sources: [source],
        },
      ],
    artifacts: [
      {
        id: `design-doc-${number}`,
        title: "Org brain design doc",
        description: "Phase 2a PR Companion IA.",
        status: "current",
        url: "https://docs.example.com/neura-org-brain",
        sources: [source],
      },
    ],
    test_media: testMedia,
    discussed_in:
      discussions ?? [
        {
          id: `slack-thread-${number}`,
          title: "#neura-dev PR review thread",
          location: "Slack",
          occurred_at: "2026-05-10T20:10:00.000Z",
          url: "https://slack.example.com/thread",
          sources: [source],
        },
      ],
    compiled_summary: [
      {
        id: `summary-${number}`,
        text: "This PR adds the PR Companion route and review decision surface.",
        sources: [source],
      },
    ],
    per_asker_addenda: [
      {
        id: `asker-${number}`,
        text: "You discussed this PR with Sapna yesterday.",
        reason: "You are a participant in the private review thread.",
        sources: [source],
      },
    ],
  };
}
