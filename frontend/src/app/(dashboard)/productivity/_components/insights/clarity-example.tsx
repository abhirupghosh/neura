"use client";

import { useState, type ReactNode } from "react";
import { Check, Minus } from "lucide-react";

import {
  CLARITY_CRITERIA,
  type ClarityExampleItem,
  type ClarityHighlight,
} from "@/lib/api/productivity";

import { Chip, ExampleCard, MetaLine, OutcomeChip, TranscriptLink, when } from "./example-parts";
import { CRITERION_LABELS, humanLabel } from "./insight-meta";

interface Props {
  item: ClarityExampleItem;
}

/** Prompts longer than this start collapsed. */
const COLLAPSE_AT = 360;
/** Spec: a criterion is present when its probability is ≥ 0.5. */
const PRESENT_AT = 0.5;

/**
 * One annotated prompt: the text, which of the five clarity habits it
 * shows (with the model's confidence on hover), its score and how the
 * session ended.
 */
export function ClarityExample({ item }: Props) {
  const [expanded, setExpanded] = useState(false);
  const text = item.text ?? "";
  const long = text.length > COLLAPSE_AT;
  const score = item.spec_score;

  return (
    <ExampleCard testId="clarity-example">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <MetaLine parts={[when(item.ts), item.repo, item.tool, item.task_type ? humanLabel({}, item.task_type) : null]} />
        <div className="flex flex-wrap items-center gap-1.5">
          {typeof score === "number" && Number.isFinite(score) ? (
            <Chip title="Clarity score, estimated (0-100)">
              Clarity <span className="font-medium tabular-nums">{Math.round(score * 100)}</span>
            </Chip>
          ) : null}
          {item.outcome ? <OutcomeChip outcome={item.outcome} /> : null}
        </div>
      </div>

      {text ? (
        <div className="relative">
          <pre
            data-testid="clarity-prompt"
            className={
              "whitespace-pre-wrap break-words rounded-lg bg-muted/60 p-2.5 font-mono text-xs leading-relaxed text-foreground/90 " +
              (long && !expanded ? "max-h-32 overflow-hidden" : "")
            }
          >
            {highlight(text, item.highlights)}
          </pre>
          {item.text_source === "preview" ? (
            <p className="mt-1 text-[11px] text-muted-foreground">Preview only: the full prompt was not stored.</p>
          ) : null}
          {item.text_truncated && (expanded || !long) ? (
            <p className="mt-1 text-[11px] text-muted-foreground">Truncated: the transcript has the full prompt.</p>
          ) : null}
          {long ? (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              aria-expanded={expanded}
              className="mt-1 text-xs text-interactive underline-offset-2 hover:underline"
            >
              {expanded ? "Show less" : "Show full prompt"}
            </button>
          ) : null}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">Prompt text is only shown to its author.</p>
      )}

      <ul className="flex flex-wrap gap-1.5" aria-label="Clarity habits">
        {CLARITY_CRITERIA.map((c) => {
          const p = item.criteria?.[c];
          const known = typeof p === "number" && Number.isFinite(p);
          const met = known && p >= PRESENT_AT;
          const conf = known ? `${Math.round(p * 100)}% likely` : "not scored";
          const label = CRITERION_LABELS[c];
          return (
            <li key={c}>
              <Chip tone={met ? "success" : "muted"} title={`${label}: ${conf}`}>
                {met ? <Check aria-hidden className="size-3" /> : <Minus aria-hidden className="size-3" />}
                <span>{label}</span>
                <span className="sr-only">{met ? ", present" : ", missing"} ({conf})</span>
              </Chip>
            </li>
          );
        })}
      </ul>

      <div>
        <TranscriptLink sessionId={item.session_id} />
      </div>
    </ExampleCard>
  );
}

function isSpan(m: unknown, len: number): m is ClarityHighlight {
  if (!m || typeof m !== "object") return false;
  const { start, end } = m as { start?: unknown; end?: unknown };
  return (
    typeof start === "number" &&
    typeof end === "number" &&
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    end > start &&
    end <= len
  );
}

/**
 * Wrap the backend's `[{start, end, criterion}]` offset spans in `<mark>`.
 * Anything else (absent, an older dict shape, out-of-range or overlapping
 * spans) degrades to plain text for that span or the whole prompt.
 */
export function highlight(text: string, highlights: unknown): ReactNode {
  if (!Array.isArray(highlights) || highlights.length === 0) return text;
  const spans = highlights.filter((m): m is ClarityHighlight => isSpan(m, text.length)).sort((a, b) => a.start - b.start);
  if (spans.length === 0) return text;
  const out: ReactNode[] = [];
  let at = 0;
  for (const m of spans) {
    if (m.start < at) continue;
    if (m.start > at) out.push(text.slice(at, m.start));
    out.push(
      <mark
        key={`${m.start}-${m.end}`}
        title={m.criterion ? CRITERION_LABELS[m.criterion as keyof typeof CRITERION_LABELS] ?? m.criterion : undefined}
        className="rounded-sm bg-surface-success px-0.5 text-surface-success-foreground"
      >
        {text.slice(m.start, m.end)}
      </mark>,
    );
    at = m.end;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}
