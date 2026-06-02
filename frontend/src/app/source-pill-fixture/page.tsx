import type { Metadata } from "next"
import { notFound } from "next/navigation"

import { SourcePillFixture } from "./source-pill-fixture"

export const metadata: Metadata = {
  title: "Source Pill Fixture | Neura",
  description: "Deterministic source-pill fixture for visual verification.",
}

export default function SourcePillFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound()
  }

  return <SourcePillFixture />
}
