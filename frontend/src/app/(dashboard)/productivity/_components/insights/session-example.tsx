"use client";

import type { SessionExampleItem } from "@/lib/api/productivity";

import { truncate } from "../format";
import { Chip, ExampleCard, MetaLine, OutcomeChip, TranscriptLink, when } from "./example-parts";
import { humanLabel } from "./insight-meta";

interface Props {
  item: SessionExampleItem;
}

/** One session: how it started, how it ended, anything a rule flagged. */
export function SessionExample({ item }: Props) {
  const prompts =
    typeof item.prompts === "number" ? `${item.prompts} prompt${item.prompts === 1 ? "" : "s"}` : null;
  return (
    <ExampleCard testId="session-example">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <MetaLine
          parts={[when(item.ts), item.repo, item.tool, prompts, item.task_type ? humanLabel({}, item.task_type) : null]}
        />
        <div className="flex flex-wrap items-center gap-1.5">
          {typeof item.clarity === "number" && Number.isFinite(item.clarity) ? (
            <Chip title="Session clarity score, estimated (0-100)">
              Clarity <span className="font-medium tabular-nums">{Math.round(item.clarity)}</span>
            </Chip>
          ) : null}
          <OutcomeChip outcome={item.outcome} confidence={item.outcome_confidence} />
        </div>
      </div>
      <div>
        <p className="mb-1 text-[11px] font-medium text-muted-foreground">First prompt</p>
        <p className="line-clamp-4 whitespace-pre-wrap break-words rounded-lg bg-muted/60 p-2.5 font-mono text-xs leading-relaxed text-foreground/90">
          {truncate(item.first_prompt_preview, 600)}
        </p>
      </div>
      {item.failure_modes?.length ? (
        <ul className="flex flex-wrap gap-1.5" aria-label="Confirmed failure modes">
          {item.failure_modes.map((m) => (
            <li key={m}>
              <Chip tone="warning" title="Confirmed by a rule">
                {humanLabel({}, m)}
              </Chip>
            </li>
          ))}
        </ul>
      ) : null}
      <div>
        <TranscriptLink sessionId={item.session_id} />
      </div>
    </ExampleCard>
  );
}
