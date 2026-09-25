"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { ThemeItem } from "@/lib/api/productivity";

import { truncate } from "../format";
import { Chip, ExampleCard, MetaLine, when } from "./example-parts";
import { DRAFT_TARGET_LABELS, draftLocation, humanLabel } from "./insight-meta";

interface Props {
  item: ThemeItem;
}

const pctText = (v: number | null) =>
  typeof v === "number" && Number.isFinite(v) ? `${Math.round(v * 100)}%` : "—";

/**
 * A recurring review theme: the evidence (exemplar comments) and a draft
 * rule or skill to copy. The draft is template-filled and never applied
 * automatically; the person decides.
 */
export function ThemeExample({ item }: Props) {
  const target = item.draft?.target ?? "claude_rule";
  const path = draftLocation(item.draft, item.slip_type);
  return (
    <ExampleCard testId="theme-example">
      <div className="flex flex-col gap-1">
        <h3 className="text-sm font-medium [text-wrap:balance]">{item.title}</h3>
        <MetaLine
          parts={[
            `${item.n_comments} comments`,
            `${item.n_prs} PRs`,
            item.n_authors > 1 ? `${item.n_authors} reviewers` : null,
            item.path_area,
            item.last_seen ? `last seen ${when(item.last_seen)}` : null,
          ]}
        />
        <div className="flex flex-wrap gap-1.5">
          <Chip>{humanLabel({}, item.slip_type)}</Chip>
          <Chip title="Share of these comments a clearer prompt would likely have avoided (estimated)">
            Preventable by prompt {pctText(item.preventable_share)}
          </Chip>
          <Chip title="Share of these comments that were addressed">Addressed {pctText(item.addressed_rate)}</Chip>
        </div>
      </div>

      {item.exemplars?.length ? (
        <div>
          <p className="mb-1 text-[11px] font-medium text-muted-foreground">What reviewers said</p>
          <ul className="flex flex-col gap-1.5">
            {item.exemplars.map((e) => (
              <li key={e.comment_id} className="rounded-lg bg-muted/60 p-2.5 text-xs leading-relaxed">
                <p className="whitespace-pre-wrap break-words">{truncate(e.body_preview, 320)}</p>
                <a
                  href={e.pr_url}
                  target="_blank"
                  rel="noreferrer"
                  className="mt-1 inline-flex max-w-full items-center gap-0.5 text-[11px] text-interactive underline-offset-2 hover:underline"
                >
                  <span className="truncate font-mono">{e.path ?? prLabel(e.pr_url)}</span>
                  <ArrowUpRight aria-hidden className="size-3 shrink-0" />
                </a>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {item.draft?.markdown ? (
        <DraftBlock
          markdown={item.draft.markdown}
          targetLabel={humanLabel(DRAFT_TARGET_LABELS, target)}
          path={path}
          pathGlob={item.draft.path_glob}
        />
      ) : null}
    </ExampleCard>
  );
}

function prLabel(url: string): string {
  const m = /github\.com\/([^/]+\/[^/]+)\/pull\/(\d+)/.exec(url);
  return m ? `${m[1]}#${m[2]}` : url;
}

interface DraftProps {
  markdown: string;
  targetLabel: string;
  path: string;
  pathGlob: string | null;
}

/** The copyable draft: where it would go, the markdown, a Copy button. */
export function DraftBlock({ markdown, targetLabel, path, pathGlob }: DraftProps) {
  const [copied, setCopied] = useState<"idle" | "done" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(markdown);
      setCopied("done");
    } catch {
      setCopied("failed");
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied("idle"), 1600);
  };

  return (
    <section aria-label="Draft rule" className="flex min-w-0 flex-col gap-1.5 rounded-lg border p-2.5" data-testid="draft-block">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs font-medium">Draft {targetLabel.toLowerCase()}</p>
          <p className="truncate font-mono text-[11px] text-muted-foreground" title={path}>
            {path}
            {pathGlob ? <span> · applies to {pathGlob}</span> : null}
          </p>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => void onCopy()} aria-label="Copy draft">
          {copied === "done" ? <Check aria-hidden className="size-3.5" /> : <Copy aria-hidden className="size-3.5" />}
          {copied === "done" ? "Copied" : copied === "failed" ? "Copy failed" : "Copy"}
        </Button>
      </div>
      <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md bg-muted/60 p-2.5 font-mono text-[11px] leading-relaxed">
        <code>{markdown}</code>
      </pre>
      <p className="text-[11px] text-muted-foreground">Suggestion, review before adding.</p>
      <span className="sr-only" role="status" aria-live="polite">
        {copied === "done" ? "Draft copied to clipboard" : ""}
      </span>
    </section>
  );
}
