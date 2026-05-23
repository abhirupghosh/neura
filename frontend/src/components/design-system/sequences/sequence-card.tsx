"use client";

import Link from "next/link";
import { GitBranch } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import type { ActionSequence, SequenceSignal } from "@/lib/design-system/types";

import { SignalChip } from "./signal-chip";
import { STATUS_BADGE_CLASSES } from "./constants";

interface SequenceCardProps {
  sequence: ActionSequence;
  /** Number of steps in this sequence, if known. Empty until rolled up. */
  stepCount?: number;
}

/**
 * Single tile in the populated index gallery. Renders the sequence's name,
 * slug, status, feature area, step count, and a row of signal chips.
 *
 * Today this component runs only against a fixture or once the DB is seeded.
 * The index page hides the whole gallery section behind `length > 0` so the
 * component never has to handle "empty" inline.
 */
export function SequenceCard({ sequence, stepCount }: SequenceCardProps) {
  const signals: SequenceSignal[] = sequence.emits_signals ?? [];

  return (
    <Link
      href={`/design-system/sequences/${sequence.slug}`}
      className="block min-w-0 focus-visible:outline-none"
    >
      {/*
       * NEURA-533 item 4: titles were overflowing mid-word
       * ("Branch C — Discard AI draft, w") on narrow cards. The
       * `min-w-0` ladder on every flex ancestor lets the inner
       * `truncate` actually take effect (without it, flex defaults to
       * `min-width: auto` which equals the content's intrinsic width
       * and bypasses truncation). The `overflow-hidden` on the Card
       * itself is the backstop in case a child sneaks past truncation.
       */}
      <Card className="group h-full min-w-0 overflow-hidden transition-all hover:border-primary/40 hover:shadow-md focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring">
        <CardHeader className="pb-3">
          <div className="flex min-w-0 items-start justify-between gap-2">
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="flex min-w-0 items-center gap-2">
                <GitBranch className="h-3.5 w-3.5 shrink-0 text-primary" />
                <code
                  className="min-w-0 truncate font-mono text-[11px] text-muted-foreground"
                  title={sequence.slug}
                >
                  {sequence.slug}
                </code>
              </div>
              <CardTitle
                className="min-w-0 truncate text-base font-semibold"
                title={sequence.name}
              >
                {sequence.name}
              </CardTitle>
            </div>
            <Badge
              variant="outline"
              className={cn(
                "shrink-0",
                STATUS_BADGE_CLASSES[sequence.status] ?? "text-[10px] uppercase tracking-wider",
              )}
            >
              {sequence.status}
            </Badge>
          </div>
          {sequence.description ? (
            <CardDescription className="line-clamp-2 break-words text-xs">
              {sequence.description}
            </CardDescription>
          ) : null}
        </CardHeader>

        <CardContent className="flex flex-wrap items-center gap-2 pt-0 text-[11px]">
          {sequence.feature_area ? (
            <Badge variant="secondary" className="text-[10px]">
              {sequence.feature_area}
            </Badge>
          ) : null}
          {typeof stepCount === "number" ? (
            <Badge variant="outline" className="text-[10px]">
              {stepCount} {stepCount === 1 ? "step" : "steps"}
            </Badge>
          ) : null}
          {signals.length > 0 ? (
            <span className="flex items-center gap-1">
              {signals.map((s) => (
                <SignalChip key={s} signal={s} compact />
              ))}
            </span>
          ) : null}
        </CardContent>
      </Card>
    </Link>
  );
}
