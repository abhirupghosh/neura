"use client";

import { ArrowRight, BookOpen, Sparkles } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

import { ProposalDialog } from "./proposal-dialog";
import { SeedHandoffDialog } from "./seed-handoff-dialog";

/**
 * The hero shown when no `action_sequences` rows exist yet (today's reality).
 *
 * This is the primary screenshot for the lens until seeding happens, so the
 * layout deliberately teaches *what* a sequence is and *how* to seed one.
 * Two large, equally-weighted cards drive the two natural actions:
 *   1. Read the proposal (understand the model)
 *   2. Seed the first sequence (act on it via an LLM)
 *
 * No real data is required for any of this; both cards open self-contained
 * dialogs.
 */
export function EmptyStateHero() {
  return (
    <div className="flex flex-col gap-8" data-testid="sequences-empty-hero">
      <div className="flex max-w-3xl flex-col gap-4">
        <div className="flex items-center gap-2">
          <Badge variant="outline" className="gap-1.5 text-[10px] uppercase tracking-wider">
            <span aria-hidden className="size-1.5 rounded-full bg-surface-warning-foreground" />
            zero sequences yet
          </Badge>
          <span className="text-xs text-muted-foreground">
            Database tables exist, no rows have been seeded.
          </span>
        </div>

        <h1 className="text-4xl font-semibold tracking-tight">
          Canonical user journeys.
        </h1>

        <p className="text-base leading-relaxed text-muted-foreground">
          A <strong className="font-semibold text-foreground">sequence</strong>{" "}
          is the design-time blueprint of how a user moves through the product
          to accomplish a goal: branching at decision points, gated by
          confidence, emitting learning signals on the way. Today, none have
          been authored. This lens lets you read the proposal, hand the seed
          brief to an LLM, and review the resulting tree when it lands.
        </p>
      </div>

      <div
        className="grid gap-4 lg:grid-cols-2"
        data-testid="sequences-empty-actions"
      >
        <ProposalDialog>
          <Card className="group cursor-pointer transition-all hover:border-primary/40 hover:shadow-md">
            <CardHeader className="pb-3">
              <div className="mb-2 flex size-9 items-center justify-center rounded-md bg-primary/10 text-primary">
                <BookOpen className="size-4" />
              </div>
              <CardTitle className="text-lg font-semibold">
                Read the proposal
              </CardTitle>
              <CardDescription className="text-sm">
                The plain-English brief that motivates the two new tables.
                Covers decision fan-outs, confidence gates, and learning-signal
                emission with concrete patterns from the QA-agent flows doc.
              </CardDescription>
            </CardHeader>
            <CardContent className="pt-0">
              <div className="flex items-center gap-1.5 text-sm font-medium text-primary group-hover:gap-2.5 group-hover:transition-all">
                Open explainer
                <ArrowRight className="size-3.5" />
              </div>
            </CardContent>
          </Card>
        </ProposalDialog>

        <SeedHandoffDialog>
          <Card className="group cursor-pointer transition-all hover:border-primary/40 hover:shadow-md">
            <CardHeader className="pb-3">
              <div className="mb-2 flex size-9 items-center justify-center rounded-md bg-primary/10 text-primary">
                <Sparkles className="size-4" />
              </div>
              <CardTitle className="text-lg font-semibold">
                Seed the first sequence
              </CardTitle>
              <CardDescription className="text-sm">
                A 10-minute brief you can copy and paste into any LLM. It asks
                the model to generate the journey{" "}
                <em>&ldquo;QA agent uses an AI-suggested reply draft&rdquo;</em>{" "}
                as a YAML-shaped seed against{" "}
                <code className="font-mono">action_sequences</code> and{" "}
                <code className="font-mono">sequence_steps</code>.
              </CardDescription>
            </CardHeader>
            <CardContent className="pt-0">
              <div className="flex items-center gap-1.5 text-sm font-medium text-primary group-hover:gap-2.5 group-hover:transition-all">
                Open seed brief
                <ArrowRight className="size-3.5" />
              </div>
            </CardContent>
          </Card>
        </SeedHandoffDialog>
      </div>
    </div>
  );
}
