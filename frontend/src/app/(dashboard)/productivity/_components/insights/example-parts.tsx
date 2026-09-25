"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

import { cn } from "@/lib/utils";

import { formatTimestamp } from "../format";
import { OUTCOME_LABELS, humanLabel } from "./insight-meta";

export type ChipTone = "neutral" | "success" | "warning" | "info" | "muted";

const TONE: Record<ChipTone, string> = {
  neutral: "border-border bg-card text-foreground/85",
  success: "border-surface-success-border bg-surface-success text-surface-success-foreground",
  warning: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  info: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  muted: "border-dashed border-border bg-transparent text-muted-foreground",
};

interface ChipProps {
  tone?: ChipTone;
  title?: string;
  className?: string;
  children: ReactNode;
}

/** Small status pill used across example cards. */
export function Chip({ tone = "neutral", title, className, children }: ChipProps) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex max-w-full items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] leading-4",
        TONE[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Outcome tone: satisfied reads as success, not-done/abandoned as a warning (never red). */
export function outcomeTone(outcome: string | null | undefined): ChipTone {
  if (outcome === "satisfied") return "success";
  if (outcome === "partial") return "info";
  if (outcome === "not" || outcome === "abandoned") return "warning";
  return "muted";
}

export function OutcomeChip({ outcome, confidence }: { outcome: string | null; confidence?: number | null }) {
  const conf =
    typeof confidence === "number" && Number.isFinite(confidence)
      ? ` (${Math.round(confidence * 100)}% sure)`
      : "";
  return (
    <Chip tone={outcomeTone(outcome)} title={`Session outcome, estimated${conf}`}>
      {humanLabel(OUTCOME_LABELS, outcome ?? "unclear")}
      {conf ? <span className="opacity-70">{conf}</span> : null}
    </Chip>
  );
}

/** "Sep 22, 10:00 · repo · tool" line. */
export function MetaLine({ parts }: { parts: (string | null | undefined)[] }) {
  const shown = parts.filter((p): p is string => Boolean(p));
  return (
    <p className="flex min-w-0 flex-wrap gap-x-1.5 text-[11px] text-muted-foreground">
      {shown.map((p, i) => (
        <span key={`${i}-${p}`} className="min-w-0 truncate">
          {i > 0 ? <span aria-hidden className="mr-1.5">·</span> : null}
          {p}
        </span>
      ))}
    </p>
  );
}

export function when(ts: string | null | undefined): string | null {
  return ts ? formatTimestamp(ts) : null;
}

export function TranscriptLink({ sessionId }: { sessionId: string }) {
  return (
    <Link
      href={`/transcripts/${encodeURIComponent(sessionId)}`}
      className="inline-flex items-center gap-0.5 text-xs text-interactive underline-offset-2 hover:underline"
    >
      Open transcript
      <ArrowUpRight aria-hidden className="size-3" />
    </Link>
  );
}

/** Card frame for one example in the drawer. */
export function ExampleCard({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <li data-testid={testId} className="flex min-w-0 flex-col gap-2 rounded-xl border bg-card p-3">
      {children}
    </li>
  );
}
