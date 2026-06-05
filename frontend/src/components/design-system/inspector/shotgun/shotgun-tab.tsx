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
import { ExternalLink, Loader2, Sparkles } from "lucide-react";

import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { useSession } from "@/lib/auth/client";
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
  if (!iso) return "Not set";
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

/**
 * NEURA-533 item 9: shotgun launches require a per-user Better Auth
 * session (the backend uses the user's identity to attribute writes).
 * Before this fix the user could click "Launch", fill out the dialog,
 * submit, and only then see the red "Per-user auth required" banner —
 * a wasted round-trip and a confusing UX.
 *
 * The launch CTA is now disabled when there's no session, with a
 * tooltip pointing the user to sign in. The session check is also
 * surfaced as a small banner in the empty state so the affordance
 * isn't hidden behind a hover.
 */
function LaunchButton({
  onClick,
  hasSession,
  variant = "default",
  testId,
  label = "Launch shotgun",
  size = "sm",
}: {
  onClick: () => void;
  hasSession: boolean;
  variant?: "default" | "outline";
  testId?: string;
  label?: string;
  size?: "sm" | "default";
}) {
  const disabled = !hasSession;
  const button = (
    <Button
      type="button"
      size={size}
      variant={variant}
      disabled={disabled}
      onClick={onClick}
      data-testid={testId}
      data-shotgun-launch-disabled={disabled ? "true" : "false"}
    >
      <Sparkles className="mr-1.5 size-3.5" />
      {label}
    </Button>
  );

  if (!disabled) return button;

  const disabledTrigger = (
    <Button
      type="button"
      size={size}
      variant={variant}
      aria-disabled="true"
      className="cursor-not-allowed opacity-50 active:scale-100"
      onClick={(event) => {
        event.preventDefault();
      }}
      data-testid={testId}
      data-shotgun-launch-disabled="true"
    >
      <Sparkles className="mr-1.5 size-3.5" />
      {label}
    </Button>
  );

  return (
    <TooltipProvider delayDuration={120}>
      <Tooltip>
        <TooltipTrigger asChild>
          {disabledTrigger}
        </TooltipTrigger>
        <TooltipContent side="bottom" className="max-w-xs text-xs">
          Sign in to launch a shotgun; runs are attributed to the
          authenticated user.{" "}
          <Link
            href="/login"
            className="font-medium underline underline-offset-2"
          >
            Open sign-in
          </Link>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

export function ShotgunTab({ kind, slug }: ShotgunTabProps) {
  const { data: session } = useSession();
  const hasSession = !!session?.user;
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
          <Sparkles className="size-4 text-muted-foreground" />
          <p className="font-medium">No prototype runs yet.</p>
        </div>
        <p className="text-xs text-muted-foreground">
          Launch a shotgun to generate several visual variants of{" "}
          <code className="font-mono">{slug}</code> in parallel, then leave
          per-variant feedback to seed a follow-up run.
        </p>
        {!hasSession ? (
          <p
            className="rounded-md border border-surface-warning-border bg-surface-warning px-2.5 py-1.5 text-[11px] text-surface-warning-foreground"
            data-testid="shotgun-empty-auth-warning"
          >
            Sign in to launch; runs are attributed to the authenticated
            user.{" "}
            <Link href="/login" className="font-medium underline underline-offset-2">
              Open sign-in
            </Link>
            .
          </p>
        ) : null}
        <LaunchButton
          onClick={() => setLaunchOpen(true)}
          hasSession={hasSession}
          testId="shotgun-empty-launch"
        />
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
      {/* NEURA-534: nudge users toward the new main-stage route — the
          tab pane is too narrow for the full canvas experience, so we
          surface an inline "open in main stage" CTA. The tab stays
          mounted as a fallback (single-pane fallback geometry for
          tablets, deep links from existing bookmarks). */}
      <div
        data-testid="shotgun-tab-open-main-stage-banner"
        className="flex flex-wrap items-center gap-3 rounded-md border border-surface-info-border bg-surface-info px-3 py-2 text-[12px]"
      >
        <Sparkles className="size-3.5 text-surface-info-foreground" />
        <span>
          Variant cards are bigger on the main stage. Try the new
          canvas for side-by-side review.
        </span>
        <Link
          href={`/design-system/inspector/${slug}/shotgun${
            selectedId ? `?run=${selectedId}` : ""
          }`}
          data-testid="shotgun-tab-open-main-stage-link"
          className="ml-auto inline-flex items-center gap-1 rounded-md border border-surface-info-border bg-background px-2.5 py-1 text-[11px] font-medium text-surface-info-foreground hover:bg-surface-info"
        >
          Open in main stage
          <ExternalLink className="size-3" />
        </Link>
      </div>

      {/* Run picker + launch CTA */}
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-muted-foreground">
          <Sparkles className="size-3.5" />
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
          <LaunchButton
            onClick={() => setLaunchOpen(true)}
            hasSession={hasSession}
            variant="outline"
            testId="shotgun-launch-trigger"
            label="New run"
          />
        </div>
      </div>

      {runsLoading && !runs ? (
        <div
          className="flex items-center gap-2 text-xs text-muted-foreground"
          data-testid="shotgun-loading"
        >
          <Loader2 className="size-3.5 animate-spin" />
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
