"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { readLastTeamId, useTeams } from "@/lib/api/agent-orchestrator";

/**
 * Central board entry. Picks the last-selected team from localStorage
 * (falling back to the first team in the cached list) and redirects to
 * ``/teams/{teamId}/board``. Rendered briefly while the redirect
 * resolves; if no teams are cached we surface a non-fatal empty state
 * with a pointer to the Linear sync.
 *
 * Lives at ``/board`` so the sidebar can link to a single stable URL —
 * teams come and go but ``/board`` always lands you somewhere sensible.
 */
export default function BoardPage() {
  const router = useRouter();
  const { data, error, isLoading } = useTeams();

  useEffect(() => {
    if (!data) return;
    const teams = data.teams;
    if (teams.length === 0) return;
    const remembered = readLastTeamId();
    const target =
      (remembered && teams.find((t) => t.id === remembered)?.id) ||
      teams[0].id;
    router.replace(`/teams/${target}/board`);
  }, [data, router]);

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="size-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-destructive">
          Failed to load teams
        </h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {error.message ?? "The team list could not be fetched."}
        </p>
      </div>
    );
  }

  const teams = data?.teams ?? [];
  if (teams.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium">No Linear teams cached yet</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Connect Linear or run the team sync to populate this view.
        </p>
      </div>
    );
  }

  return null;
}
