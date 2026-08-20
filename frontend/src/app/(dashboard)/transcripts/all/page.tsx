/**
 * `/transcripts/all` — flat list of every telemetry session for the
 * caller (NEURA-657). Previously lived at `/transcripts`; the new landing
 * page there is the repo grid.
 */

import Link from "next/link";

import { DatabaseViewSurface } from "@/components/database-views/DatabaseViewSurface";
import type { DatabaseResourceFamily } from "@/lib/api/database-views";

const EXECUTION_RESOURCE_FAMILIES: DatabaseResourceFamily[] = [
  "telemetry_session",
  "browser_run",
];

export default function AllTranscriptsPage() {
  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <header className="flex shrink-0 items-center justify-between gap-3">
        <nav className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Link
            href="/transcripts"
            className="hover:text-foreground hover:underline underline-offset-4"
          >
            Transcripts
          </Link>
          <span aria-hidden>›</span>
          <span className="text-foreground">All sessions</span>
        </nav>
        <div className="flex items-center gap-3">
          <h1 className="text-sm font-medium text-foreground">All runs</h1>
          <Link
            href="/transcripts/graph"
            className="text-xs font-medium text-primary underline-offset-4 hover:underline"
          >
            Graph
          </Link>
        </div>
      </header>
      <DatabaseViewSurface
        resourceFamilies={EXECUTION_RESOURCE_FAMILIES}
        defaultViewName="Execution runs"
      />
    </div>
  );
}
