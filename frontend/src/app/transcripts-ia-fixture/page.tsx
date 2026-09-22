import { Suspense } from "react";
import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { TranscriptsIaFixture } from "./transcripts-ia-fixture";

export const metadata: Metadata = {
  title: "Transcripts IA Fixture | Neura",
  description:
    "Deterministic recent-sessions fixture for visual verification of the transcripts information architecture.",
};

export default function TranscriptsIaFixturePage() {
  // Dev/preview only. The fixture renders synthetic sessions through the real
  // row markup; shipping it to production would put a convincing fake list on
  // a public route.
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  // The fixture reads `?theme=` via `useSearchParams`, which needs a Suspense
  // boundary above it.
  return (
    <Suspense fallback={null}>
      <TranscriptsIaFixture />
    </Suspense>
  );
}
