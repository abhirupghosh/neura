import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { CompiledTruthStaleBanner } from "@/components/org-brain/compiled-truth-stale-banner";

export const metadata: Metadata = {
  title: "Compiled Truth Stale Fixture | Neura",
  description: "Fixture for compiled-truth stale-state rendering.",
};

export default function CompiledTruthStaleFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  return (
    <main className="min-h-screen bg-background p-8 text-foreground">
      <h1 className="text-xl font-semibold">Compiled truth stale fixture</h1>
      <section aria-labelledby="compiled-truth-state" className="mt-6 max-w-3xl">
        <h2 id="compiled-truth-state" className="text-sm font-medium">
          Entity refresh state
        </h2>
        <div className="mt-3">
          <CompiledTruthStaleBanner
            compiledTruthDirty
            lastRefreshAt="2026-05-10T14:00:00Z"
            debounceWindowSeconds={60}
          />
        </div>
      </section>
    </main>
  );
}
