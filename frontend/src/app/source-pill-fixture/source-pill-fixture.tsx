"use client"

import { useState } from "react"

import { SourcePillGroup } from "@/components/ui/source-pill-group"
import type { SourceEvidence } from "@/components/ui/source-evidence"

const evidence: SourceEvidence[] = [
  {
    id: "slack-phase-0",
    sourceSystem: "Slack",
    sourceLabel: "slack",
    metadata: "#org-brain, thread p1715300000",
    timestamp: "2026-05-10T12:30:00Z",
    sourceUrl: "https://slack.example.com/archives/org-brain/p1715300000",
    excerpt:
      "Sapna confirmed that Phase 0 should keep provenance visible on every rendered factual claim, with source pills remaining inline and the evidence drawer carrying the longer source excerpt, source metadata, timestamps, and correction action for later manual override routing.",
  },
  {
    id: "linear-td3",
    sourceSystem: "Linear",
    sourceLabel: "linear",
    metadata: "NEURA-ORG-13",
    timestamp: "2026-05-10T13:15:00Z",
    sourceUrl: "https://linear.example.com/platform/issue/NEURA-ORG-13",
    excerpt: "T-D3 builds the reusable source pill and evidence drawer.",
  },
  {
    id: "github-design",
    sourceSystem: "GitHub",
    sourceLabel: "github",
    metadata: "docs/designs/neura-org-brain.md",
    timestamp: "2026-05-10T14:00:00Z",
    sourceUrl:
      "https://github.example.com/abhirupghosh/neura/blob/main/docs/designs/neura-org-brain.md",
    excerpt:
      "Design review locked the provenance pattern: show first two source pills, summarize the remaining sources behind a +N affordance, and keep evidence one interaction away.",
  },
]

export function SourcePillFixture() {
  const [markedSource, setMarkedSource] = useState("none")

  return (
    <main className="min-h-screen bg-background p-8 text-foreground">
      <h1 className="text-xl font-semibold">Source pill fixture</h1>
      <p className="mt-6 max-w-2xl text-sm leading-6">
        Sapna is focused on the Phase 0 spike.{" "}
        <SourcePillGroup
          sources={evidence}
          drawerTitle="Fixture evidence"
          drawerDescription="Storybook is not configured in this repo; this route backs focused Playwright coverage for the reusable source-pill behavior."
          onMarkWrong={(source) => setMarkedSource(source.id)}
        />
      </p>
      <p className="mt-4 text-sm text-muted-foreground" aria-live="polite">
        Marked wrong: <span data-testid="marked-source">{markedSource}</span>
      </p>
    </main>
  )
}
