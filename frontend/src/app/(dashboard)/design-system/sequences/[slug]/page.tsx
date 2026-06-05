"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { ArrowLeft, Info } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { JourneyTimeline } from "@/components/design-system/sequences/journey-timeline";
import { SignalChip } from "@/components/design-system/sequences/signal-chip";
import { StepDrawer } from "@/components/design-system/sequences/step-drawer";
import { STATUS_BADGE_CLASSES } from "@/components/design-system/sequences/constants";
import { DEMO_SEQUENCE } from "@/components/design-system/sequences/fixtures";
import { getFieldDocs } from "@/lib/design-system/schema-docs";
import { useSequence } from "@/lib/design-system/hooks";
import type { ActionSequenceWithSteps, SequenceStep } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

/**
 * Sequence detail page. Header → prose fields → journey timeline tree.
 *
 * When loaded with `?demo=1` (and slug `demo`), the page renders the
 * built-in fixture sequence instead of fetching. This is how we exercise
 * the timeline + drawer UI today, while the real `action_sequences` table
 * is still empty.
 *
 * Once seed data ships, the demo branch becomes opt-in — the live fetch
 * via `useSequence(slug)` handles everything else with no code changes.
 */
export default function SequenceDetailPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-muted-foreground">Loading sequence…</div>}>
      <SequenceDetailInner />
    </Suspense>
  );
}

function SequenceDetailInner() {
  const params = useParams<{ slug: string }>();
  const slug = params?.slug ?? "";
  const search = useSearchParams();
  const isDemo = search?.get("demo") === "1";

  // SWR fetch is conditional: in demo mode we bypass the network entirely
  // so the page renders without a backend.
  const { data: live, error, isLoading } = useSequence(isDemo ? null : slug);
  const sequence: ActionSequenceWithSteps | null = isDemo
    ? DEMO_SEQUENCE
    : live ?? null;

  const [selectedStep, setSelectedStep] = useState<SequenceStep | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const handleSelectStep = (step: SequenceStep) => {
    setSelectedStep(step);
    setDrawerOpen(true);
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center gap-3 text-sm text-muted-foreground">
        <Link
          href="/design-system/sequences"
          className="flex items-center gap-1 font-medium text-primary hover:underline"
        >
          <ArrowLeft className="size-3.5" />
          All sequences
        </Link>
        <span>·</span>
        <code className="font-mono text-xs">{slug}</code>
        {isDemo ? (
          <Badge
            variant="outline"
            className="ml-1 border-surface-warning-border bg-surface-warning text-[10px] uppercase tracking-wider text-surface-warning-foreground"
          >
            demo fixture
          </Badge>
        ) : null}
      </div>

      {sequence ? (
        <DetailBody
          sequence={sequence}
          onSelectStep={handleSelectStep}
          selectedStepId={selectedStep?.id ?? null}
        />
      ) : (
        <DetailMissing
          slug={slug}
          isLoading={isLoading}
          error={(error as Error) ?? null}
        />
      )}

      <StepDrawer
        step={selectedStep}
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
      />
    </div>
  );
}

interface DetailBodyProps {
  sequence: ActionSequenceWithSteps;
  selectedStepId: string | null;
  onSelectStep: (step: SequenceStep) => void;
}

function DetailBody({
  sequence,
  selectedStepId,
  onSelectStep,
}: DetailBodyProps) {
  const stepCount = sequence.steps.length;
  const signals = sequence.emits_signals ?? [];

  return (
    <TooltipProvider delayDuration={150}>
      {/* Header */}
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-baseline gap-3">
          <h1 className="text-3xl font-semibold tracking-tight">
            {sequence.name}
          </h1>
          <Badge
            variant="outline"
            className={cn(
              STATUS_BADGE_CLASSES[sequence.status] ?? "",
              "h-6 px-2 text-[10px]",
            )}
          >
            {sequence.status}
          </Badge>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px]">
            {sequence.slug}
          </code>
          {sequence.feature_area ? (
            <Badge variant="secondary">{sequence.feature_area}</Badge>
          ) : null}
          <Badge variant="outline">
            {stepCount} {stepCount === 1 ? "step" : "steps"}
          </Badge>
          {signals.map((s) => (
            <SignalChip key={s} signal={s} />
          ))}
        </div>
        {sequence.description ? (
          <p className="max-w-3xl text-sm leading-relaxed text-muted-foreground">
            {sequence.description}
          </p>
        ) : null}
      </header>

      {/* Prose fields card */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">Intent &amp; context</CardTitle>
          <CardDescription>
            The four prose fields the AI agent reads at retrieval time.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-5 md:grid-cols-2">
          <ProseField
            field="user_goal"
            label="User goal"
            value={sequence.user_goal}
          />
          <ProseField
            field="when_used"
            label="When used"
            value={sequence.when_used}
          />
          <ProseField
            field="preconditions"
            label="Preconditions"
            value={sequence.preconditions}
          />
          <ProseField
            field="expected_outcome"
            label="Expected outcome"
            value={sequence.expected_outcome}
          />
        </CardContent>
      </Card>

      {/* Journey timeline */}
      <section className="flex flex-col gap-2">
        <div className="flex items-baseline justify-between">
          <h2 className="text-lg font-semibold tracking-tight">Journey</h2>
          <p className="text-xs text-muted-foreground">
            Click any node to inspect its{" "}
            <code className="font-mono">sequence_steps</code> row.
          </p>
        </div>
        <JourneyTimeline
          steps={sequence.steps}
          selectedStepId={selectedStepId}
          onSelectStep={onSelectStep}
        />
      </section>
    </TooltipProvider>
  );
}

interface ProseFieldProps {
  field: string;
  label: string;
  value: string | null;
}

function ProseField({ field, label, value }: ProseFieldProps) {
  const docs = getFieldDocs("action_sequences", field);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
        <span>{label}</span>
        <code className="font-mono text-[10px] text-muted-foreground/70">
          ({field})
        </code>
        {docs?.description ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={`Schema doc for ${field}`}
                className="text-muted-foreground/60 hover:text-foreground"
              >
                <Info className="size-3" />
              </button>
            </TooltipTrigger>
            <TooltipContent side="top" className="max-w-xs text-xs">
              {docs.description.replace(/[*_`]/g, "")}
            </TooltipContent>
          </Tooltip>
        ) : null}
      </div>
      <p className="text-sm leading-relaxed text-foreground/90">
        {value && value.trim().length > 0 ? (
          value
        ) : (
          <span className="italic text-muted-foreground">Not set</span>
        )}
      </p>
    </div>
  );
}

function DetailMissing({
  slug,
  isLoading,
  error,
}: {
  slug: string;
  isLoading: boolean;
  error: Error | null;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">No sequence at this slug</CardTitle>
        <CardDescription>
          {isLoading
            ? "Looking it up…"
            : error
              ? error.message
              : `The /api/design-system/sequences/${slug} endpoint returned no row.`}
        </CardDescription>
      </CardHeader>
      <CardContent className="text-sm text-muted-foreground">
        <p>
          The <code className="font-mono">action_sequences</code> table is
          currently empty; no journeys have been seeded yet. To preview the
          detail page UI against a built-in fixture, open{" "}
          <Link
            href="/design-system/sequences/demo?demo=1"
            className="font-medium text-primary hover:underline"
          >
            /design-system/sequences/demo?demo=1
          </Link>
          .
        </p>
      </CardContent>
    </Card>
  );
}
