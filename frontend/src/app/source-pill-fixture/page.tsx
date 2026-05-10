import { notFound } from "next/navigation"

import { SourcePillFixture } from "./source-pill-fixture"

export default function SourcePillFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound()
  }

  return <SourcePillFixture />
}
