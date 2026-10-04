"use client";

/**
 * The session family's digest (telemetry migration 025), above the
 * conversation: what the family set out to do, how it ended, the decisions
 * and their reasons, the dead ends, the gotchas, the follow-ups and the PRs —
 * the page a teammate reads instead of the transcript.
 *
 * Collapsed by default to one or two lines (title, outcome, goal, PR links):
 * the conversation is what this route is for, and the panel shares its
 * fixed-height column, so it is `shrink-0` and its details scroll inside a
 * bounded box rather than pushing the conversation off screen.
 *
 * Renders nothing until a digest exists. Most sessions have none — digests are
 * written once a person's session family has been idle for a while, and only
 * where they are enabled — and a failed lookup is not worth an error banner
 * over a transcript that loaded fine.
 */

import { useId, useState, type ReactNode } from "react";
import Link from "next/link";
import { ChevronDown, ExternalLink } from "lucide-react";

import { Button } from "@/components/ui/button";
import { formatRelative } from "@/lib/format-relative";
import { useTelemetrySessionDigest, type TelemetrySessionDigest } from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import { DigestOutcomeBadge } from "../../_components/digest-outcome";

/** PR links shown on the collapsed line; the rest are under "Details". */
const INLINE_PRS = 3;

/**
 * Only GitHub links leave the app: the URL is built server-side from fact
 * rows, but a link out is still checked before it is counted or rendered.
 */
const GITHUB_URL = /^https:\/\/github\.com\//;

export function SessionDigestPanel({ sessionId }: { sessionId: string }) {
  const { data } = useTelemetrySessionDigest(sessionId);
  if (!data) return null;
  return <DigestCard digest={data} />;
}

function DigestCard({ digest }: { digest: TelemetrySessionDigest }) {
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  // Filtered once, so the "+N PRs" count and the details toggle never
  // count a link that would not render.
  const prs = (digest.artifacts?.prs ?? []).filter((pr) => GITHUB_URL.test(pr.url));
  const generatedAt = new Date(digest.generated_at);
  const coveredThrough = digest.source_watermark ? new Date(digest.source_watermark) : null;
  const hasDetails =
    digest.decisions.length +
      digest.dead_ends.length +
      digest.gotchas.length +
      digest.follow_ups.length +
      prs.length >
    0;

  return (
    <section
      aria-label="Session digest"
      className="shrink-0 rounded-lg border bg-card px-3 py-2 text-sm"
      data-testid="session-digest"
    >
      <div className="flex min-w-0 items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
              Digest
            </span>
            <h2
              className="min-w-0 truncate font-medium text-foreground"
              title={digest.title}
              data-testid="session-digest-title"
            >
              {digest.title}
            </h2>
            <DigestOutcomeBadge outcome={digest.outcome} />
            {!digest.is_root && (
              // A subagent shows its family's page; say so, and link the root.
              <Link
                href={`/transcripts/${digest.family_root_session_id}`}
                className="text-xs text-muted-foreground underline-offset-2 hover:underline"
                data-testid="session-digest-family-link"
              >
                of the parent session
              </Link>
            )}
            {prs.slice(0, INLINE_PRS).map((pr) => (
              <PrLink key={`${pr.repo}#${pr.number}`} repo={pr.repo} number={pr.number} url={pr.url} />
            ))}
            {prs.length > INLINE_PRS && (
              <span className="text-xs text-muted-foreground">+{prs.length - INLINE_PRS} PRs</span>
            )}
          </div>
          {digest.goal && (
            <p
              className={cn("mt-0.5 text-muted-foreground", !open && "line-clamp-2")}
              data-testid="session-digest-goal"
            >
              {digest.goal}
            </p>
          )}
        </div>
        {hasDetails && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 shrink-0 gap-1 px-2 text-xs"
            aria-expanded={open}
            aria-controls={detailsId}
            onClick={() => setOpen((value) => !value)}
            data-testid="session-digest-toggle"
          >
            {open ? "Hide" : "Details"}
            <ChevronDown
              aria-hidden
              className={cn("size-3.5 transition-transform", open && "rotate-180")}
            />
          </Button>
        )}
      </div>

      {open && (
        <div
          id={detailsId}
          className="mt-2 max-h-[40vh] space-y-3 overflow-auto border-t pt-2"
          data-testid="session-digest-details"
        >
          <DigestSection
            title="Decisions"
            items={digest.decisions.map((d) => (
              <>
                <span className="text-foreground">{d.what}</span>
                {d.why && <> — {d.why}</>}
                {d.alternatives_rejected.length > 0 && (
                  <span className="text-muted-foreground/80">
                    {" "}
                    (rejected: {d.alternatives_rejected.join("; ")})
                  </span>
                )}
              </>
            ))}
          />
          <DigestSection
            title="Dead ends"
            items={digest.dead_ends.map((d) => (
              <>
                <span className="text-foreground">{d.tried}</span>
                {d.why_failed && <> — {d.why_failed}</>}
              </>
            ))}
          />
          <DigestSection
            title="Gotchas"
            items={digest.gotchas.map((g) => (
              <>
                <span className="text-foreground">{g.symptom}</span>
                {g.cause && <> — cause: {g.cause}</>}
                {g.fix && <> — fix: {g.fix}</>}
              </>
            ))}
          />
          <DigestSection title="Follow-ups" items={digest.follow_ups.map((f) => <>{f}</>)} />
          <DigestSection
            title="Pull requests"
            items={prs.map((pr) => (
              <PrLink
                key={`${pr.repo}#${pr.number}`}
                repo={pr.repo}
                number={pr.number}
                url={pr.url}
                showRepo
              />
            ))}
          />
          <p className="text-[11px] text-muted-foreground" data-testid="session-digest-footer">
            Written by a model from the redacted conversation
            {digest.source_sessions > 1 ? ` of ${digest.source_sessions} sessions` : ""}
            {!Number.isNaN(generatedAt.getTime()) && (
              <span title={generatedAt.toLocaleString()}> · {formatRelative(generatedAt)}</span>
            )}
            {coveredThrough && !Number.isNaN(coveredThrough.getTime()) && (
              <span title={coveredThrough.toLocaleString()}>
                {" "}
                · covers activity through {coveredThrough.toLocaleDateString()}
              </span>
            )}
          </p>
        </div>
      )}
    </section>
  );
}

function DigestSection({ title, items }: { title: string; items: ReactNode[] }) {
  if (items.length === 0) return null;
  return (
    <div data-testid={`session-digest-section-${title.toLowerCase().replace(/\s+/g, "-")}`}>
      <h3 className="mb-1 text-xs font-medium text-foreground">{title}</h3>
      <ul className="list-disc space-y-1 pl-4 text-muted-foreground">
        {items.map((item, index) => (
          // Items have no id of their own and never reorder within a render.
          <li key={index} className="break-words">
            {item}
          </li>
        ))}
      </ul>
    </div>
  );
}

function PrLink({
  repo,
  number,
  url,
  showRepo = false,
}: {
  repo: string;
  number: number;
  url: string;
  showRepo?: boolean;
}) {
  // Callers pass filtered PRs; kept as a last guard on the link itself.
  if (!GITHUB_URL.test(url)) return null;
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-0.5 font-mono text-xs text-interactive hover:underline"
      title={`${repo}#${number}`}
      data-testid="session-digest-pr"
    >
      {showRepo ? `${repo}#${number}` : `#${number}`}
      <ExternalLink aria-hidden className="size-3" />
    </a>
  );
}
