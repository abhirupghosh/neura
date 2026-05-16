/**
 * Inspector "Shotgun" tab — wraps the run history, the active-run grid,
 * the launch dialog, and the regenerate CTA into one panel.
 *
 * Selected run is mirrored to ``?run=<uuid>`` in the URL — same pattern
 * the Code tab uses for the active language/version. Polling on the
 * active run is handled inside ``useShotgunRun`` (every 2s while in
 * ``pending|running``, parked otherwise).
 *
 * Scope note (Phase 5): "Promote to canonical" is intentionally left
 * out — no backend endpoint exists yet to set
 * ``Prototype.is_live_rendition`` from this surface. The existing
 * Prototypes tab already shows the canonical badge; once a write API
 * lands this tab can mount that control next to the regenerate CTA.
 */
"use client";

import { useCallback, useMemo, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  useShotgunRun,
  useShotgunRuns,
} from "@/lib/design-system/shotgun";
import type {
  BlockCodeKind,
  PrototypeRun,
} from "@/lib/design-system/types";
import { LaunchDialog } from "./launch-dialog";
import { RegenerateButton } from "./regenerate-button";
import { RunStatusBanner } from "./run-status-banner";
import { VariantGrid } from "./variant-grid";

interface ShotgunTabProps {
  kind: BlockCodeKind;
  slug: string;
}

function readRunIdFromUrl(): string | null {
  if (typeof window === "undefined") return null;
  const url = new URL(window.location.href);
  return url.searchParams.get("run");
}

function writeRunIdToUrl(runId: string | null) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (runId) url.searchParams.set("run", runId);
  else url.searchParams.delete("run");
  window.history.replaceState({}, "", url.toString());
}

function formatRunStamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

export function ShotgunTab({ kind, slug }: ShotgunTabProps) {
  const { data: runs, isLoading: runsLoading } = useShotgunRuns(kind, slug);

  // Selected run id: explicit user pick (URL or click). Falls back to
  // the newest run once the list loads — derived, not stored, so we
  // never touch state from an effect.
  const [userPickedId, setUserPickedId] = useState<string | null>(() =>
    readRunIdFromUrl(),
  );

  const selectedId = useMemo<string | null>(() => {
    if (userPickedId) return userPickedId;
    if (runs && runs.length > 0) return runs[0].id;
    return null;
  }, [runs, userPickedId]);

  // Reflect selection into the URL inside the change handler so we
  // never call setState from an effect (lint rule
  // ``react-hooks/set-state-in-effect``).
  const selectRun = useCallback((runId: string | null) => {
    setUserPickedId(runId);
    writeRunIdToUrl(runId);
  }, []);

  const { data: activeRun, error: runError } = useShotgunRun(selectedId);

  const [launchOpen, setLaunchOpen] = useState(false);

  const onLaunched = useCallback(
    (run: PrototypeRun) => {
      selectRun(run.id);
    },
    [selectRun],
  );

  const sortedRuns = useMemo<PrototypeRun[]>(
    () => runs ?? [],
    [runs],
  );

  // Empty state — block has no runs yet.
  if (!runsLoading && sortedRuns.length === 0) {
    return (
      <div
        className="flex flex-col items-start gap-3 rounded-md border border-dashed bg-muted/30 p-4 text-sm"
        data-testid="shotgun-empty"
      >
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-muted-foreground" />
          <p className="font-medium">No prototype runs yet.</p>
        </div>
        <p className="text-xs text-muted-foreground">
          Launch a shotgun to generate several visual variants of{" "}
          <code className="font-mono">{slug}</code> in parallel, then leave
          per-variant feedback to seed a follow-up run.
        </p>
        <Button
          type="button"
          size="sm"
          onClick={() => setLaunchOpen(true)}
          data-testid="shotgun-empty-launch"
        >
          <Sparkles className="mr-1.5 h-3.5 w-3.5" />
          Launch shotgun
        </Button>
        <LaunchDialog
          open={launchOpen}
          onOpenChange={setLaunchOpen}
          kind={kind}
          slug={slug}
          onLaunched={onLaunched}
        />
      </div>
    );
  }

  return (
    <div
      className="flex flex-col gap-3"
      data-testid="shotgun-tab"
      data-kind={kind}
      data-slug={slug}
    >
      {/* Run picker + launch CTA */}
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-muted-foreground">
          <Sparkles className="h-3.5 w-3.5" />
          Run
          <select
            value={selectedId ?? ""}
            onChange={(e) => selectRun(e.target.value || null)}
            className="h-7 rounded-md border border-input bg-background px-1.5 text-xs font-mono normal-case tracking-normal"
            data-testid="shotgun-run-select"
          >
            {sortedRuns.map((r) => (
              <option key={r.id} value={r.id}>
                {formatRunStamp(r.created_at)} · {r.status} · n={r.count}
                {r.parent_run_id ? " · child" : ""}
              </option>
            ))}
          </select>
        </label>

        <div className="ml-auto flex items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setLaunchOpen(true)}
            data-testid="shotgun-launch-trigger"
          >
            <Sparkles className="mr-1.5 h-3.5 w-3.5" />
            New run
          </Button>
        </div>
      </div>

      {runsLoading && !runs ? (
        <div
          className="flex items-center gap-2 text-xs text-muted-foreground"
          data-testid="shotgun-loading"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Loading runs…
        </div>
      ) : null}

      {runError ? (
        <div
          className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive"
          data-testid="shotgun-run-error"
        >
          Failed to load this run: {(runError as Error).message}
        </div>
      ) : null}

      {activeRun ? (
        <>
          <RunStatusBanner run={activeRun} />
          <VariantGrid run={activeRun} />
          <div
            className={cn(
              "flex flex-wrap items-center gap-2 border-t pt-3",
            )}
          >
            <Badge variant="outline" className="font-mono text-[10px]">
              run {activeRun.id.slice(0, 8)}
            </Badge>
            {activeRun.parent_run_id ? (
              <Badge variant="outline" className="font-mono text-[10px]">
                child of {activeRun.parent_run_id.slice(0, 8)}
              </Badge>
            ) : null}
            <span className="text-[11px] text-muted-foreground">
              {activeRun.model}
            </span>
            <div className="ml-auto">
              <RegenerateButton
                kind={kind}
                slug={slug}
                run={activeRun}
                onLaunched={onLaunched}
              />
            </div>
          </div>
        </>
      ) : null}

      <LaunchDialog
        open={launchOpen}
        onOpenChange={setLaunchOpen}
        kind={kind}
        slug={slug}
        onLaunched={onLaunched}
      />
    </div>
  );
}
