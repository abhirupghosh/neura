"use client";

/**
 * ``/automations`` list view (project 014, Phase 3 / NEURA-614).
 *
 * Layout follows the neighboring ``/projects`` + ``/tasks`` pages — a
 * single column of dense cards, no heavyweight table chrome. Filters
 * sit above the list (scope + status). The "Create automation" button
 * is admin-only per spec §Resolution of open questions item 7.
 *
 * Run history is fetched per visible row so the sparkline reflects
 * real signal, not a placeholder. The per-row hook uses SWR's cache
 * so navigating into and back out of a detail page doesn't refetch.
 */

import Link from "next/link";
import { useMemo, useState } from "react";
import { Bot, Plus } from "lucide-react";

import { useSession } from "@/lib/auth/client";
import { useAutomationRuns, useAutomations } from "@/lib/api/automations";
import { AutomationCard } from "@/components/automations/AutomationCard";
import { Button } from "@/components/ui/button";
import type { Automation, AutomationListFilters, AutomationRun } from "@/types/automations";

type StatusFilter = "all" | "active" | "paused";

function AutomationRow({ automation }: { automation: Automation }) {
  // Per-row SWR — newest-first runs feed both the "last run" stripe and
  // the 7-dot sparkline. We trim to the 14 most-recent rows to bound
  // payload size; the card itself only consumes the first 7.
  const { data: runs } = useAutomationRuns(automation.id);
  const slicedRuns: AutomationRun[] | undefined = useMemo(
    () => (runs ? runs.slice(0, 14) : undefined),
    [runs],
  );
  return <AutomationCard automation={automation} recentRuns={slicedRuns} />;
}

export default function AutomationsListPage() {
  const { data: session } = useSession();
  const role = (session?.user as { role?: string } | undefined)?.role;
  const isAdmin = role === "admin";

  const [scope, setScope] = useState<"all" | "org" | "user">("all");
  const [status, setStatus] = useState<StatusFilter>("all");

  const filters = useMemo<AutomationListFilters | undefined>(() => {
    const out: AutomationListFilters = {};
    if (scope !== "all") out.scope = scope;
    if (status === "active") out.paused = false;
    if (status === "paused") out.paused = true;
    return Object.keys(out).length > 0 ? out : undefined;
  }, [scope, status]);

  const { data, error, isLoading } = useAutomations(filters);
  const automations = data ?? [];

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold">Automations</h1>
          <p className="text-sm text-muted-foreground">
            Scheduled agent workflows. New runs land in chat; visit a row to inspect history.
          </p>
        </div>
        {isAdmin ? (
          <Button asChild data-testid="automations-create-button">
            <Link href="/automations/new">
              <Plus className="mr-1 size-4" /> New automation
            </Link>
          </Button>
        ) : null}
      </div>

      {/* Filter row */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1 rounded-md border bg-background p-1 text-sm">
          {(["all", "org", "user"] as const).map((opt) => (
            <button
              key={opt}
              type="button"
              data-testid={`scope-filter-${opt}`}
              onClick={() => setScope(opt)}
              className={
                "rounded px-3 py-1 text-xs transition-colors " +
                (scope === opt
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground")
              }
            >
              {opt === "all" ? "All scopes" : opt === "org" ? "Org" : "Me"}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-1 rounded-md border bg-background p-1 text-sm">
          {(["all", "active", "paused"] as const).map((opt) => (
            <button
              key={opt}
              type="button"
              data-testid={`status-filter-${opt}`}
              onClick={() => setStatus(opt)}
              className={
                "rounded px-3 py-1 text-xs capitalize transition-colors " +
                (status === opt
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:text-foreground")
              }
            >
              {opt}
            </button>
          ))}
        </div>
      </div>

      {/* Body */}
      {isLoading ? (
        <div className="space-y-2" data-testid="automations-loading">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-20 animate-pulse rounded-lg border bg-muted/40" />
          ))}
        </div>
      ) : error ? (
        <div className="rounded-lg border border-surface-error-border bg-surface-error p-4 text-sm text-surface-error-foreground">
          Failed to load automations. Try refreshing the page.
        </div>
      ) : automations.length === 0 ? (
        <div
          className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center"
          data-testid="automations-empty"
        >
          <Bot className="mb-4 size-12 text-muted-foreground" aria-hidden />
          <h3 className="text-lg font-medium">No automations yet</h3>
          <p className="mt-1 max-w-md text-sm text-muted-foreground">
            Automations run on a schedule and post their results into chat. The first one is
            usually a daily GitHub ship brief.
          </p>
          {isAdmin ? (
            <Button asChild className="mt-4">
              <Link href="/automations/new">
                <Plus className="mr-1 size-4" /> Create the first one
              </Link>
            </Button>
          ) : null}
        </div>
      ) : (
        <div className="space-y-2" data-testid="automations-list">
          {automations.map((automation) => (
            <AutomationRow key={automation.id} automation={automation} />
          ))}
        </div>
      )}
    </div>
  );
}
