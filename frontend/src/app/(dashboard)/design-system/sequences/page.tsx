"use client";

import Link from "next/link";
import { GitBranch } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { EmptyStateHero } from "@/components/design-system/sequences/empty-state-hero";
import { SchemaPreviewCard } from "@/components/design-system/sequences/schema-preview-card";
import { SequenceCard } from "@/components/design-system/sequences/sequence-card";
import { useSequences } from "@/lib/design-system/hooks";

/**
 * Lens 4 — Sequences index.
 *
 * Today (the `action_sequences` table is empty): renders a rich hero that
 * teaches what a sequence is and invites the user to seed the first one.
 * The schema-preview card sits below the hero so the designer can see the
 * exact shape of the rows they (or an LLM they hand the brief to) will be
 * filling.
 *
 * Tomorrow (post-seed): renders a gallery of `SequenceCard` tiles indexed
 * by slug. The empty-state hero collapses to a slim header and the gallery
 * becomes the primary surface.
 */
export default function SequencesIndexPage() {
  const { data: sequences, error, isLoading } = useSequences();
  const hasSequences = !!sequences && sequences.length > 0;

  return (
    <div className="flex flex-col gap-10">
      {hasSequences ? (
        <SequencesGallery sequences={sequences} />
      ) : (
        <>
          <EmptyStateHero />
          <SchemaPreviewCard />
          <FootnoteBlock isLoading={isLoading} error={error as Error | undefined} />
        </>
      )}
    </div>
  );
}

function SequencesGallery({
  sequences,
}: {
  sequences: NonNullable<ReturnType<typeof useSequences>["data"]>;
}) {
  return (
    <>
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">Sequences</h1>
          <Badge variant="outline" className="text-[10px] uppercase tracking-wider">
            {sequences.length} canonical
          </Badge>
        </div>
        <p className="max-w-3xl text-sm text-muted-foreground">
          Canonical user journeys captured against{" "}
          <code className="font-mono">action_sequences</code> and{" "}
          <code className="font-mono">sequence_steps</code>. Pick a card to
          open the journey tree.
        </p>
      </div>

      {/*
       * NEURA-533 items 4, 5: phone viewports (320px) clipped the cards at
       * 300px wide which caused titles to overflow mid-word. The new
       * `auto-fill, minmax(min(280px, 100%), 1fr)` template means we get
       * one column below ~600px viewport (cards stretch to full width
       * with proper truncation) and snap to two/three on tablet/desktop
       * without ever producing a row narrower than 280px.
       */}
      <ul
        className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(min(280px,100%),1fr))]"
        data-testid="sequences-gallery"
      >
        {sequences.map((seq) => (
          <li key={seq.id}>
            <SequenceCard sequence={seq} />
          </li>
        ))}
      </ul>

      <p className="text-xs text-muted-foreground">
        Want to add another? Use the{" "}
        <Link
          href="/design-system/sequences"
          className="font-medium text-primary hover:underline"
        >
          seed-handoff brief
        </Link>{" "}
        to open the empty-state view by clearing rows in the database, or hand
        the brief to your favourite LLM and persist the result through your
        seeding workflow.
      </p>
    </>
  );
}

function FootnoteBlock({
  isLoading,
  error,
}: {
  isLoading: boolean;
  error: Error | undefined;
}) {
  return (
    <div className="flex flex-col gap-1 text-xs text-muted-foreground">
      <div className="flex items-center gap-2">
        <GitBranch className="size-3" />
        <span className="font-medium uppercase tracking-wider">
          Foundation status
        </span>
      </div>
      <p>
        Reading from{" "}
        <code className="font-mono">/api/design-system/sequences</code>. The
        endpoint responds, but the rows just don&apos;t exist yet.
      </p>
      {isLoading ? <p>Fetching latest list…</p> : null}
      {error ? (
        <p className="text-surface-error-foreground">
          Index probe failed: {error.message}. The empty-state above still
          renders so the lens stays usable.
        </p>
      ) : null}
      <p>
        See also{" "}
        <Link
          href="/design-system/sequences/demo?demo=1"
          className="font-medium text-primary hover:underline"
          data-testid="sequences-demo-link"
        >
          /design-system/sequences/demo?demo=1
        </Link>{" "}
        to preview the detail page against a built-in fixture (no DB rows
        required).
      </p>
    </div>
  );
}
