"use client";

/**
 * One review finding as a conversation: the reviewer's report (what happens,
 * the code it points at, evidence, checks, suggested change), then the
 * replies on its GitHub thread. Used by the Overview detail pane and, in a
 * collapsible card, inline in the Code tab.
 */
import { ArrowRight, Bot, ChevronDown, ExternalLink } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";
import type { ReviewEvidence, ReviewPanelFinding, ReviewPanelReply } from "@/lib/api/reviews";
import { findingLocation, fixPromptForFinding } from "@/lib/reviews/fix-prompt";
import { isUnresolved } from "@/lib/reviews/verdict";
import {
  shortSha,
  statusLabel,
  statusSourceLabel,
  statusTone,
  TONE_CLASS,
} from "@/components/pr-companion/review/review-format";

import { CopyFixButton } from "./copy-fix-button";
import { ReviewMarkdown } from "./markdown";
import { SecurityShield, SeverityChip } from "./review-glyphs";

const VERIFICATION_LABEL: Record<string, string> = {
  verified: "Verified by re-check",
  unverified: "Not verified",
  refuted_by_verifier: "Refuted by the verifier",
};

/** "Fixed in abc1234" / "in commit abc1234": the commit a reply names. */
export function namedCommit(body: string): string | null {
  const m = /\b(?:fixed in|fix in|in commit|commit)\s+`?([0-9a-f]{7,40})\b/i.exec(body);
  return m ? m[1].toLowerCase() : null;
}

export function FindingTitle({ finding }: { finding: ReviewPanelFinding }) {
  return (
    <span className="flex w-full min-w-0 max-w-full items-center gap-1.5">
      <SeverityChip severity={finding.severity} />
      <SecurityShield category={finding.category} />
      <span className="min-w-0 flex-1 truncate font-medium">{finding.title}</span>
    </span>
  );
}

export function FindingReport({
  finding,
  pr,
  onViewInDiff,
}: {
  finding: ReviewPanelFinding;
  pr: { repo: string; number: number };
  onViewInDiff?: () => void;
}) {
  const source = statusSourceLabel(finding.status_source);
  const resolved = !isUnresolved(finding);
  return (
    <article className="min-w-0 max-w-full space-y-4" data-testid={`review-finding-report-${finding.id}`}>
      <header className="flex min-w-0 flex-wrap items-start justify-between gap-2">
        <h3 className="min-w-0 flex-1 text-sm">
          <FindingTitle finding={finding} />
        </h3>
        <div className="flex shrink-0 items-center gap-1">
          {finding.status !== "open" ? (
            <span
              className={cn("rounded border px-1.5 py-0.5 text-xs", TONE_CLASS[statusTone(finding.status)])}
            >
              {statusLabel(finding.status)}
              {source ? ` · ${source}` : ""}
            </span>
          ) : null}
          {!resolved ? (
            <CopyFixButton
              prompt={fixPromptForFinding(finding, pr)}
              variant="ghost"
              testId="review-finding-copy-fix"
            />
          ) : null}
          {onViewInDiff ? (
            <Button type="button" variant="ghost" size="xs" onClick={onViewInDiff}>
              View in diff
              <ArrowRight aria-hidden />
            </Button>
          ) : null}
        </div>
      </header>

      <FindingMeta finding={finding} />

      {finding.existing_code ? (
        <CodeExcerpt
          path={finding.path}
          start={finding.start_line}
          end={finding.end_line}
          code={finding.existing_code}
        />
      ) : null}

      <FindingThread finding={finding} />
    </article>
  );
}

function FindingMeta({ finding }: { finding: ReviewPanelFinding }) {
  const items: string[] = [];
  if (finding.category) items.push(finding.category);
  if (finding.taxonomy_class) items.push(finding.taxonomy_class);
  if (finding.confidence != null) items.push(`confidence ${finding.confidence}%`);
  if (finding.blocking) items.push("blocking");
  if (finding.resolved_by_bot_sha) items.push(`fixed in ${shortSha(finding.resolved_by_bot_sha)}`);
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-xs text-muted-foreground">
      <code className="max-w-full break-all rounded bg-muted px-1 py-0.5 text-foreground">
        {findingLocation(finding)}
      </code>
      {items.map((t) => (
        <span key={t}>· {t}</span>
      ))}
      {finding.verification ? (
        <span
          className={cn(
            "rounded border px-1",
            finding.verification === "verified"
              ? TONE_CLASS.success
              : finding.verification === "refuted_by_verifier"
                ? TONE_CLASS.warning
                : TONE_CLASS.muted
          )}
        >
          {VERIFICATION_LABEL[finding.verification] ?? finding.verification}
        </span>
      ) : null}
      {finding.github_comment_url ? (
        <a
          href={finding.github_comment_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-text-link hover:underline"
        >
          GitHub thread <ExternalLink className="size-3" aria-hidden />
        </a>
      ) : null}
    </div>
  );
}

export function CodeExcerpt({
  path,
  start,
  end,
  code,
}: {
  path: string;
  start: number;
  end: number | null;
  code: string;
}) {
  const lines = code.replace(/\n$/, "").split("\n");
  return (
    <figure className="overflow-hidden rounded-md border" data-testid="review-code-excerpt">
      <figcaption className="border-b bg-muted/40 px-3 py-1.5 font-mono text-xs text-muted-foreground">
        {path}:{end && end !== start ? `${start}-${end}` : start}
      </figcaption>
      <pre className="max-w-full overflow-x-hidden bg-background py-2 font-mono text-xs leading-5">
        {lines.map((line, i) => (
          <div key={i} className="flex min-w-0">
            <span className="w-12 shrink-0 pr-3 text-right text-muted-foreground select-none">
              {start + i}
            </span>
            <code className="min-w-0 flex-1 pr-3 break-all whitespace-pre-wrap">{line || " "}</code>
          </div>
        ))}
      </pre>
    </figure>
  );
}

/** The reviewer's message (body, evidence, checks, suggestion) and the replies. */
export function FindingThread({ finding }: { finding: ReviewPanelFinding }) {
  const body = (finding.body || finding.explanation_md || "").trim();
  const explanation =
    !finding.explanation_is_fallback && finding.explanation_md.trim() !== body
      ? finding.explanation_md.trim()
      : "";
  const evidence = finding.evidence ?? [];
  const claims = finding.claims_to_check ?? [];
  const replies = finding.replies ?? [];
  return (
    <ol className="space-y-3 border-l pl-3" data-testid="review-finding-thread">
      <li className="space-y-3">
        <Author name="neura-review" bot />
        {body ? <ReviewMarkdown>{body}</ReviewMarkdown> : null}
        {finding.suggestion ? (
          <section>
            <h4 className="text-xs">Suggested change</h4>
            <pre className="mt-1 max-w-full overflow-x-hidden rounded-md border bg-muted/40 p-2 font-mono text-xs break-all whitespace-pre-wrap">
              {finding.suggestion}
            </pre>
          </section>
        ) : null}
        {evidence.length > 0 ? <EvidenceList evidence={evidence} /> : null}
        {claims.length > 0 ? (
          <section>
            <h4 className="text-xs">Claims to check</h4>
            <ul className="mt-1 space-y-1">
              {claims.map((c, i) => (
                <li key={i} className="break-all font-mono text-xs">
                  <span className="text-foreground">{c.kind}</span>
                  {c.args.map((a) => (
                    <span key={a.name} className="text-muted-foreground">
                      {" "}
                      {a.name}=<span className="text-foreground">{a.value}</span>
                    </span>
                  ))}
                </li>
              ))}
            </ul>
          </section>
        ) : null}
      </li>
      {explanation ? (
        <li className="space-y-2">
          <Author name="neura-review" bot note="explanation" />
          <ReviewMarkdown>{explanation}</ReviewMarkdown>
        </li>
      ) : null}
      {replies.map((r) => (
        <ReplyItem key={r.id} reply={r} />
      ))}
    </ol>
  );
}

function EvidenceList({ evidence }: { evidence: ReviewEvidence[] }) {
  return (
    <section>
      <h4 className="text-xs">Evidence</h4>
      <ul className="mt-1 space-y-2">
        {evidence.map((e, i) => {
          const where = [
            e.repo,
            e.path
              ? `${e.path}${e.start_line ? `:${e.start_line}${e.end_line && e.end_line !== e.start_line ? `-${e.end_line}` : ""}` : ""}`
              : null,
            e.package ? `${e.package}${e.version ? `@${e.version}` : ""}` : null,
            e.sha ? shortSha(e.sha) : null,
          ]
            .filter(Boolean)
            .join(" · ");
          return (
            <li key={i} className="space-y-1 text-xs">
              <div className="flex flex-wrap items-center gap-2 font-mono text-muted-foreground">
                <span className="rounded border px-1 text-foreground">{e.kind}</span>
                {where ? <span className="min-w-0 break-all">{where}</span> : null}
                {e.same_violation != null ? (
                  <span>{e.same_violation ? "same defect" : "not affected"}</span>
                ) : null}
              </div>
              {e.quote ? (
                <pre className="max-w-full overflow-x-hidden rounded border bg-muted/40 p-2 font-mono break-all whitespace-pre-wrap">
                  {e.quote}
                </pre>
              ) : null}
              {e.note ? <p className="text-muted-foreground">{e.note}</p> : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ReplyItem({ reply }: { reply: ReviewPanelReply }) {
  const named = namedCommit(reply.body);
  return (
    <li className="space-y-2" data-testid={`review-reply-${reply.id}`}>
      <Author
        name={reply.author || "unknown"}
        bot={reply.author_is_bot}
        note={reply.author_is_pr_author ? "author" : undefined}
        time={reply.created_at}
        sha={named ?? reply.head_sha}
        shaLabel={named ? "fix" : "at"}
      />
      <ReviewMarkdown>{reply.body}</ReviewMarkdown>
    </li>
  );
}

function Author({
  name,
  bot = false,
  note,
  time,
  sha,
  shaLabel,
}: {
  name: string;
  bot?: boolean;
  note?: string;
  time?: string | null;
  sha?: string | null;
  shaLabel?: string;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
      {bot ? <Bot className="size-3.5 text-muted-foreground" aria-hidden /> : null}
      <span className="font-medium">{name}</span>
      {note ? <span className="text-muted-foreground">{note}</span> : null}
      {time ? <span className="text-muted-foreground">{formatTimeAgo(time)}</span> : null}
      {sha ? (
        <span className="text-muted-foreground">
          {shaLabel ? `${shaLabel} ` : ""}
          <code className="rounded bg-muted px-1 font-mono text-[11px] text-foreground">
            {shortSha(sha)}
          </code>
        </span>
      ) : null}
    </div>
  );
}

/** Collapsible inline card for the Code tab, titled "P1 <title>". */
export function InlineFindingCard({
  finding,
  pr,
  defaultOpen = true,
}: {
  finding: ReviewPanelFinding;
  pr: { repo: string; number: number };
  defaultOpen?: boolean;
}) {
  const resolved = !isUnresolved(finding);
  return (
    <details
      id={`review-finding-${finding.id}`}
      open={defaultOpen && !resolved}
      className="group my-2 scroll-mt-24 rounded-md border bg-card text-card-foreground"
      data-testid={`review-inline-finding-${finding.id}`}
    >
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-sm">
        <span className="min-w-0 flex-1">
          <FindingTitle finding={finding} />
        </span>
        {resolved ? (
          <span className={cn("rounded border px-1.5 text-xs", TONE_CLASS[statusTone(finding.status)])}>
            {statusLabel(finding.status)}
          </span>
        ) : null}
        <ChevronDown className="size-4 text-muted-foreground transition-transform group-open:rotate-180" aria-hidden />
      </summary>
      <div className="space-y-3 border-t px-3 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <FindingMeta finding={finding} />
          {!resolved ? (
            <CopyFixButton prompt={fixPromptForFinding(finding, pr)} variant="ghost" />
          ) : null}
        </div>
        <FindingThread finding={finding} />
      </div>
    </details>
  );
}
