import { Suspense } from "react"
import type { Metadata } from "next"
import { notFound } from "next/navigation"

import { TranscriptPreview } from "./transcript-preview"

export const metadata: Metadata = {
  title: "Transcript Preview | Neura",
  description: "Deterministic conversation-reader fixture for visual verification.",
}

export default function TranscriptPreviewPage() {
  if (process.env.NODE_ENV === "production") {
    notFound()
  }

  // `TranscriptPreview` reads the URL controls through `useSearchParams`,
  // which Next requires to sit under a Suspense boundary or the whole route
  // opts out of static rendering at build time. The precedent route
  // (`source-pill-fixture`) needs no boundary because it takes no params.
  return (
    <Suspense fallback={null}>
      <TranscriptPreview />
    </Suspense>
  )
}
