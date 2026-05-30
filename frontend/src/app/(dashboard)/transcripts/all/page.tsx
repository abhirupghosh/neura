/**
 * `/transcripts/all` — flat list of every telemetry session for the
 * caller (NEURA-657). Previously lived at `/transcripts`; the new landing
 * page there is the repo grid.
 */

import Link from "next/link";

import { SessionsList } from "../_components/sessions-list";

export default function AllTranscriptsPage() {
  return (
    <div className="flex h-full flex-col gap-4">
      <div>
        <nav className="mb-1 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Link
            href="/transcripts"
            className="hover:text-foreground hover:underline underline-offset-4"
          >
            Transcripts
          </Link>
          <span aria-hidden>›</span>
          <span className="text-foreground">All sessions</span>
        </nav>
        <h1 className="text-xl font-semibold">All sessions</h1>
        <p className="text-sm text-muted-foreground">
          Every laptop telemetry session, newest first.
        </p>
      </div>
      <SessionsList />
    </div>
  );
}
