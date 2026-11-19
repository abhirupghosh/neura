"use client";

/**
 * Pull request: the description as markdown, then the existing GitHub
 * conversation panel (comments, reviews and its composer).
 */
import dynamic from "next/dynamic";

import type { ReviewPanelPullRequest } from "@/lib/api/reviews";
import { formatTimeAgo } from "@/lib/utils/time";

import { ReviewMarkdown } from "./markdown";

const PrConversationPanel = dynamic(
  () =>
    import("@/components/pr-companion/conversation/pr-conversation-panel").then(
      (mod) => mod.PrConversationPanel
    ),
  { ssr: false }
);

export function PullRequestTab({
  owner,
  repo,
  prNumber,
  pr,
}: {
  owner: string;
  repo: string;
  prNumber: number;
  pr: ReviewPanelPullRequest | null | undefined;
}) {
  const body = pr?.body?.trim() ?? "";
  return (
    <div className="space-y-5">
      <article className="rounded-lg border" data-testid="review-pr-description">
        <header className="flex flex-wrap items-center gap-2 border-b bg-muted/40 px-4 py-2 text-sm">
          <span className="font-medium">{pr?.author ?? "Author"}</span>
          <span className="text-muted-foreground">opened this pull request</span>
          {pr?.updated_at ? (
            <span className="text-xs text-muted-foreground">updated {formatTimeAgo(pr.updated_at)}</span>
          ) : null}
        </header>
        <div className="px-4 py-3">
          {body ? (
            <ReviewMarkdown className="max-w-[80ch]" allowHtml>
              {body}
            </ReviewMarkdown>
          ) : (
            <p className="text-sm text-muted-foreground">
              {pr ? "No description provided." : "The description is not in Neura's GitHub cache yet."}
            </p>
          )}
        </div>
      </article>
      <PrConversationPanel owner={owner} repo={repo} prNumber={prNumber} />
    </div>
  );
}
