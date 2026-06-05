/**
 * Shotgun main stage, the canvas-sized right pane of the new
 * ``/inspector/[slug]/shotgun`` route.
 *
 * Composes:
 *   - Run picker header (dropdown of past runs, "+ New run" CTA).
 *   - Run details row (id · variants · cost · status).
 *   - N-column variant grid (variant cards ≥480px on desktop,
 *     1-column on tablet, swipe carousel on mobile).
 *   - Sticky bottom action bar (Regenerate with feedback, Promote
 *     selected, Discard).
 *
 * The bottom bar lights up Promote when exactly one variant is
 * "selected", selection follows the user's most recent thumbs-up or
 * "Use as base" toggle. We don't render a separate selection radio
 * group because users were already using votes as their stake; making
 * that the source of truth keeps the surface lean.
 */
"use client";

import { Suspense, useCallback, useMemo, useReducer, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useSWRConfig } from "swr";
import { AlertCircle, Loader2, Sparkles, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useSession } from "@/lib/auth/client";
import {
  promotePrototypeToCanonical,
  shotgunKey,
  useShotgunRun,
  useShotgunRuns,
} from "@/lib/design-system/shotgun";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import type {
  BlockCodeKind,
  Prototype,
  PrototypeFeedback,
  PrototypeRun,
  PrototypeRunWithVariants,
} from "@/lib/design-system/types";
import { LaunchDialog } from "../inspector/shotgun/launch-dialog";
import { RegenerateButton } from "../inspector/shotgun/regenerate-button";
import { ShotgunLightbox } from "../shotgun/shotgun-lightbox";
import { VariantCardLarge } from "./variant-card-large";
import { MobileCarousel } from "./mobile-carousel";

interface MainStageProps {
  kind: BlockCodeKind;
  slug: string;
}

function formatRunStamp(iso: string | null | undefined): string {
  if (!iso) return ",";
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

// Rough USD cost per variant for the default image model. Surfaced on
// the run details row so the user can sanity-check before regenerate.
const COST_PER_VARIANT_USD = 0.04;

// ---------------------------------------------------------------------------
// Promote state machine (promotingId + promoteError always transition together)
// ---------------------------------------------------------------------------

type PromoteState = { promotingId: string | null; promoteError: string | null };
type PromoteAction =
  | { type: "start"; variantId: string }
  | { type: "success" }
  | { type: "error"; message: string };

function promoteReducer(_state: PromoteState, action: PromoteAction): PromoteState {
  switch (action.type) {
    case "start":
      return { promotingId: action.variantId, promoteError: null };
    case "success":
      return { promotingId: null, promoteError: null };
    case "error":
      return { promotingId: null, promoteError: action.message };
  }
}

const PROMOTE_INITIAL: PromoteState = { promotingId: null, promoteError: null };

export function MainStage({ kind, slug }: MainStageProps) {
  return (
    <Suspense fallback={<MainStageLoading />}>
      <MainStageInner kind={kind} slug={slug} />
    </Suspense>
  );
}

function MainStageInner({ kind, slug }: MainStageProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { mutate } = useSWRConfig();
  const { data: session } = useSession();
  const hasSession = !!session?.user;

  const { data: runs, isLoading: runsLoading } = useShotgunRuns(kind, slug);

  // The active run is the explicit ``?run=…`` if present; else newest.
  const explicitRunId = searchParams?.get("run") ?? null;
  const selectedId = useMemo<string | null>(() => {
    if (explicitRunId) return explicitRunId;
    if (runs && runs.length > 0) return runs[0].id;
    return null;
  }, [runs, explicitRunId]);

  const selectRun = useCallback(
    (runId: string | null) => {
      const next = new URLSearchParams(searchParams?.toString() ?? "");
      if (runId) next.set("run", runId);
      else next.delete("run");
      const query = next.toString();
      router.replace(
        query
          ? `/design-system/inspector/${slug}/shotgun?${query}`
          : `/design-system/inspector/${slug}/shotgun`,
        { scroll: false },
      );
    },
    [router, searchParams, slug],
  );

  const { data: activeRun, error: runError } = useShotgunRun(selectedId);

  const [launchOpen, setLaunchOpen] = useState(false);
  const onLaunched = useCallback(
    (run: PrototypeRun) => {
      selectRun(run.id);
    },
    [selectRun],
  );

  // Per-card "use as base", local to the page. Reset when the run
  // changes so checkboxes don't carry across.
  const [useAsBaseIds, setUseAsBaseIds] = useState<Set<string>>(
    () => new Set(),
  );
  const onToggleUseAsBase = useCallback((id: string, next: boolean) => {
    setUseAsBaseIds((prev) => {
      const out = new Set(prev);
      if (next) out.add(id);
      else out.delete(id);
      return out;
    });
  }, []);

  // NEURA-546: shared lightbox state. ``activeId`` is the variant whose
  // image was clicked, null when the dialog is closed.
  const [lightboxId, setLightboxId] = useState<string | null>(null);
  const onExpand = useCallback((id: string) => setLightboxId(id), []);

  const sortedVariants = useMemo(
    () =>
      activeRun
        ? activeRun.variants.toSorted(
            (a, b) =>
              (a.variant_index ?? 999) - (b.variant_index ?? 999),
          )
        : [],
    [activeRun],
  );
  const activeVariantIds = useMemo(
    () => new Set(sortedVariants.map((variant) => variant.id)),
    [sortedVariants],
  );
  const activeUseAsBaseIds = useMemo(() => {
    if (useAsBaseIds.size === 0) return useAsBaseIds;
    const next = new Set<string>();
    for (const id of useAsBaseIds) {
      if (activeVariantIds.has(id)) next.add(id);
    }
    return next;
  }, [activeVariantIds, useAsBaseIds]);
  const activeLightboxId =
    lightboxId != null && activeVariantIds.has(lightboxId)
      ? lightboxId
      : null;

  // Find the current canonical for this block. Variants are ordered
  // from the run; canonical state lives on each prototype row.
  const canonicalId = useMemo<string | null>(() => {
    if (!activeRun) return null;
    const c = activeRun.variants.find((v) => v.is_live_rendition);
    return c?.id ?? null;
  }, [activeRun]);

  // Promote handler, wires the optimistic SWR update + the PATCH.
  // promotingId and promoteError always change together — managed by a reducer.
  const [promoteState, dispatchPromote] = useReducer(promoteReducer, PROMOTE_INITIAL);
  const { promotingId, promoteError } = promoteState;
  const onPromote = useCallback(
    async (variantId: string) => {
      dispatchPromote({ type: "start", variantId });
      // Optimistic: flip is_live_rendition locally so the canonical
      // badge and bottom-bar state update before the round-trip.
      const runKey = activeRun ? shotgunKey.run(activeRun.id) : null;
      if (runKey && activeRun) {
        mutate(
          runKey,
          {
            ...activeRun,
            variants: activeRun.variants.map((v) => ({
              ...v,
              is_live_rendition: v.id === variantId,
            })),
          },
          { revalidate: false },
        );
      }
      try {
        await promotePrototypeToCanonical(variantId);
        if (runKey) await mutate(runKey);
        dispatchPromote({ type: "success" });
      } catch (err) {
        // Roll back optimistic write.
        if (runKey) await mutate(runKey);
        if (err instanceof DesignSystemFetchError) {
          if (err.status === 403)
            dispatchPromote({ type: "error", message: "Sign in with a personal session to promote." });
          else dispatchPromote({ type: "error", message: `Promote failed (${err.status}).` });
        } else {
          dispatchPromote({ type: "error", message: "Network error during promote." });
        }
      }
    },
    [activeRun, mutate],
  );

  if (runsLoading && !runs) {
    return <MainStageLoading />;
  }

  // Empty state, no runs yet.
  if (!activeRun && (!runs || runs.length === 0)) {
    return (
      <ShotgunEmptyState
        slug={slug}
        kind={kind}
        hasSession={hasSession}
        launchOpen={launchOpen}
        onOpenLaunch={() => setLaunchOpen(true)}
        onLaunchOpenChange={setLaunchOpen}
        onLaunched={onLaunched}
      />
    );
  }

  return (
    <div
      data-testid="shotgun-stage-main"
      className="flex h-full min-h-0 flex-col"
    >
      <RunPickerHeader
        runs={runs ?? []}
        selectedId={selectedId}
        hasSession={hasSession}
        onSelectRun={selectRun}
        onNewRun={() => setLaunchOpen(true)}
      />

      {activeRun ? <RunDetailsRow run={activeRun} /> : null}

      {runError ? (
        <div className="border-b bg-destructive/5 px-6 py-2 text-xs text-destructive">
          Failed to load run: {(runError as Error).message}
        </div>
      ) : null}

      {/* Variant grid, desktop / tablet. */}
      <div
        data-testid="shotgun-stage-grid-wrapper"
        className="hidden flex-1 overflow-y-auto bg-muted/20 p-6 md:block"
      >
        {activeRun ? (
          <VariantGrid
            variants={activeRun.variants}
            feedbackByPrototype={activeRun.feedback_by_prototype}
            runId={activeRun.id}
            useAsBaseIds={activeUseAsBaseIds}
            onToggleUseAsBase={onToggleUseAsBase}
            canonicalId={canonicalId}
            onPromote={onPromote}
            promotingId={promotingId}
            onExpand={onExpand}
          />
        ) : null}
      </div>

      {/* NEURA-546: shared lightbox, opens on card image click. */}
      {activeRun ? (
        <ShotgunLightbox
          variants={sortedVariants}
          activeId={activeLightboxId}
          onActiveIdChange={setLightboxId}
          runId={activeRun.id}
          feedbackByPrototype={activeRun.feedback_by_prototype}
          isCanonical={activeLightboxId != null && activeLightboxId === canonicalId}
        />
      ) : null}

      {/* Mobile carousel, <768px (Tailwind sm = 640px is too narrow;
          we want everything <md to be carousel). */}
      <div
        data-testid="shotgun-stage-mobile-wrapper"
        className="block flex-1 min-h-0 md:hidden"
      >
        {activeRun ? (
          <MobileCarousel
            variants={activeRun.variants.toSorted(
              (a, b) =>
                (a.variant_index ?? 999) - (b.variant_index ?? 999),
            )}
            feedbackByPrototype={activeRun.feedback_by_prototype}
            canonicalId={canonicalId}
            onPromote={onPromote}
            promotingId={promotingId}
          />
        ) : null}
      </div>

      {activeRun ? (
        <StageActionBar
          kind={kind}
          slug={slug}
          run={activeRun}
          promoteError={promoteError}
          onLaunched={onLaunched}
          onClose={() => router.push(`/design-system/inspector/${slug}`)}
        />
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

function MainStageLoading() {
  return (
    <div
      className="flex h-full items-center justify-center text-sm text-muted-foreground"
      data-testid="shotgun-stage-loading"
    >
      <Loader2 className="mr-2 size-4 animate-spin" />
      Loading runs…
    </div>
  );
}

// ---------------------------------------------------------------------------
// ShotgunEmptyState
// ---------------------------------------------------------------------------

interface ShotgunEmptyStateProps {
  slug: string;
  kind: BlockCodeKind;
  hasSession: boolean;
  launchOpen: boolean;
  onOpenLaunch: () => void;
  onLaunchOpenChange: (open: boolean) => void;
  onLaunched: (run: PrototypeRun) => void;
}

function ShotgunEmptyState({
  slug,
  kind,
  hasSession,
  launchOpen,
  onOpenLaunch,
  onLaunchOpenChange,
  onLaunched,
}: ShotgunEmptyStateProps) {
  return (
    <div
      className="flex h-full flex-col items-start gap-3 p-8 text-sm"
      data-testid="shotgun-stage-empty"
    >
      <div className="flex items-center gap-2">
        <Sparkles className="size-4 text-muted-foreground" />
        <p className="font-medium">No prototype runs yet.</p>
      </div>
      <p className="text-xs text-muted-foreground">
        Launch a shotgun to generate several visual variants of{" "}
        <code className="font-mono">{slug}</code> in parallel, then leave
        per-variant feedback to seed a follow-up.
      </p>
      <Button
        type="button"
        onClick={onOpenLaunch}
        disabled={!hasSession}
        data-testid="shotgun-stage-empty-launch"
        className="gap-1.5"
      >
        <Sparkles className="size-3.5" />
        New run
      </Button>
      <LaunchDialog
        open={launchOpen}
        onOpenChange={onLaunchOpenChange}
        kind={kind}
        slug={slug}
        onLaunched={onLaunched}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// RunPickerHeader
// ---------------------------------------------------------------------------

interface RunPickerHeaderProps {
  runs: PrototypeRun[];
  selectedId: string | null;
  hasSession: boolean;
  onSelectRun: (runId: string | null) => void;
  onNewRun: () => void;
}

function RunPickerHeader({
  runs,
  selectedId,
  hasSession,
  onSelectRun,
  onNewRun,
}: RunPickerHeaderProps) {
  return (
    <header className="flex flex-wrap items-center gap-3 border-b px-6 py-3">
      <label className="flex items-center gap-2 text-[11px] uppercase tracking-wider text-muted-foreground">
        <Sparkles className="size-3.5" />
        Run
        <select
          value={selectedId ?? ""}
          onChange={(e) => onSelectRun(e.target.value || null)}
          data-testid="shotgun-stage-run-select"
          className="h-8 rounded-md border border-input bg-background px-2 font-mono text-xs normal-case tracking-normal"
        >
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              {formatRunStamp(r.created_at)} · {r.status} · n={r.count}
              {r.parent_run_id ? " · child" : ""}
            </option>
          ))}
        </select>
      </label>

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={onNewRun}
        disabled={!hasSession}
        data-testid="shotgun-stage-new-run"
        className="ml-auto gap-1.5"
      >
        <Sparkles className="size-3.5" />
        New run
      </Button>
    </header>
  );
}

// ---------------------------------------------------------------------------
// RunDetailsRow
// ---------------------------------------------------------------------------

interface RunDetailsRowProps {
  run: PrototypeRun;
}

function RunDetailsRow({ run }: RunDetailsRowProps) {
  return (
    <div className="flex items-center gap-3 border-b px-6 py-2 text-[11px] text-muted-foreground">
      <Badge variant="outline" className="font-mono text-[10px]">
        run {run.id.slice(0, 8)}
      </Badge>
      <span data-testid="shotgun-stage-run-variants">
        variants: <strong className="text-foreground">{run.count}</strong>
      </span>
      <span data-testid="shotgun-stage-run-cost">
        cost: <strong className="text-foreground">~${(run.count * COST_PER_VARIANT_USD).toFixed(2)}</strong>
      </span>
      <span data-testid="shotgun-stage-run-status">
        status: <strong className="text-foreground">{run.status}</strong>
      </span>
      <span className="ml-auto font-mono text-[10px]">{run.model}</span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// StageActionBar
// ---------------------------------------------------------------------------

interface StageActionBarProps {
  kind: BlockCodeKind;
  slug: string;
  run: PrototypeRunWithVariants;
  promoteError: string | null;
  onLaunched: (run: PrototypeRun) => void;
  onClose: () => void;
}

function StageActionBar({ kind, slug, run, promoteError, onLaunched, onClose }: StageActionBarProps) {
  return (
    <footer
      data-testid="shotgun-stage-action-bar"
      className="sticky bottom-0 flex flex-wrap items-center gap-3 border-t bg-card/95 px-6 py-3 backdrop-blur supports-[backdrop-filter]:bg-card/80"
    >
      <RegenerateButton kind={kind} slug={slug} run={run} onLaunched={onLaunched} />
      {promoteError ? (
        <span
          data-testid="shotgun-stage-promote-error"
          className="flex items-center gap-1.5 text-[11px] text-destructive"
        >
          <AlertCircle className="size-3.5" />
          {promoteError}
        </span>
      ) : null}
      <div className="ml-auto flex items-center gap-2">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onClose}
          data-testid="shotgun-stage-discard"
          className="gap-1.5"
        >
          <X className="size-3.5" />
          Close
        </Button>
      </div>
    </footer>
  );
}

// ---------------------------------------------------------------------------
// VariantGrid
// ---------------------------------------------------------------------------

interface VariantGridProps {
  variants: Prototype[];
  feedbackByPrototype: Record<string, PrototypeFeedback[]>;
  runId: string;
  useAsBaseIds: Set<string>;
  onToggleUseAsBase: (id: string, next: boolean) => void;
  canonicalId: string | null;
  onPromote: (variantId: string) => void | Promise<void>;
  promotingId: string | null;
  /** NEURA-546: open the shared lightbox for a clicked variant. */
  onExpand: (variantId: string) => void;
}

function VariantGrid({
  variants,
  feedbackByPrototype,
  runId,
  useAsBaseIds,
  onToggleUseAsBase,
  canonicalId,
  onPromote,
  promotingId,
  onExpand,
}: VariantGridProps) {
  const sorted = variants.toSorted(
    (a, b) => (a.variant_index ?? 999) - (b.variant_index ?? 999),
  );

  if (sorted.length === 0) {
    return (
      <div
        className="flex h-full items-center justify-center text-sm text-muted-foreground"
        data-testid="shotgun-stage-grid-empty"
      >
        No variants yet, the engine is still working on this run.
      </div>
    );
  }

  return (
    <div
      data-testid="shotgun-stage-grid"
      className={cn(
        // NEURA-546: Pinterest-style masonry, replaces the previous
        // auto-fit grid (gridTemplateColumns: repeat(auto-fit,
        // minmax(480px, 1fr))) which forced every card into the
        // same row height. CSS multi-column packs natural card
        // heights tightly and supports bigger defaults (~1.4x).
        // Breakpoints chosen so the default 1440px canvas sees two
        // wide columns and ultra-wide displays scale to three.
        "columns-1 gap-6 [&>*]:mb-6 [&>*]:break-inside-avoid",
        "md:columns-1 lg:columns-2 2xl:columns-3",
      )}
    >
      {sorted.map((v) => (
        <VariantCardLarge
          key={v.id}
          variant={v}
          runId={runId}
          feedback={feedbackByPrototype[v.id] ?? []}
          useAsBase={useAsBaseIds.has(v.id)}
          onToggleUseAsBase={(next) => onToggleUseAsBase(v.id, next)}
          isCanonical={canonicalId === v.id}
          onPromote={() => void onPromote(v.id)}
          promoting={promotingId === v.id}
          onExpand={onExpand}
        />
      ))}
    </div>
  );
}
