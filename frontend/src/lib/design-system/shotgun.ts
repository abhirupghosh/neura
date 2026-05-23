/**
 * Typed helpers + SWR hooks for the prototype "shotgun" surface
 * (migration 008 / Phase 3 of the designer-IDE work).
 *
 * A shotgun run kicks off a background task that asks an image model for
 * ``count`` variants of a single block, writes them as ``Prototype`` rows
 * tagged with ``run_id`` + ``variant_index``, and the user pours feedback
 * back over those variants to seed a follow-up run.
 *
 * Five block kinds carry shotgun runs (component / section / screen /
 * page / flow). The singular kind comes in here and is mapped to the URL
 * plural — same shape as ``block-code.ts``. All requests ride through
 * ``/api/proxy/design-system/...`` so the shared ``API_AUTH_TOKEN`` and
 * per-user Better Auth identity attach server-side.
 */

import useSWR, { type SWRConfiguration } from "swr";
import {
  designSystemFetcher,
  designSystemMutate,
} from "./fetcher";
import type {
  BlockCodeKind,
  Prototype,
  PrototypeFeedback,
  PrototypeRun,
  PrototypeRunWithVariants,
  PrototypeVote,
  ShotgunImageSize,
} from "./types";

// Singular kind → plural URL segment. Mirror of the backend
// ``_SHOTGUN_BLOCK_KINDS`` route registration in
// ``src/neura/design_system/router.py``.
const KIND_PATH: Record<BlockCodeKind, string> = {
  component: "components",
  section: "sections",
  screen: "screens",
  page: "pages",
  flow: "flows",
};

function plural(kind: BlockCodeKind): string {
  return KIND_PATH[kind];
}

// ---------- Run lifecycle ----------

export interface LaunchShotgunInput {
  /** 1..12 variants. Backend default is 5. */
  count?: number;
  focus_prompt?: string | null;
  parent_run_id?: string | null;
  image_size?: ShotgunImageSize;
}

/**
 * POST ``/api/design-system/{kind}/{slug}/shotgun`` — launch a new
 * shotgun run. Returns the run immediately at status ``pending`` while a
 * background task drives generation.
 */
export async function launchShotgun(
  kind: BlockCodeKind,
  slug: string,
  body: LaunchShotgunInput = {},
): Promise<PrototypeRun> {
  return designSystemMutate<PrototypeRun>(
    "POST",
    `/${plural(kind)}/${slug}/shotgun`,
    body,
  );
}

/** GET ``/api/design-system/shotgun/{run_id}`` — run + variants + feedback. */
export async function getShotgunRun(
  runId: string,
): Promise<PrototypeRunWithVariants> {
  return designSystemFetcher<PrototypeRunWithVariants>(`/shotgun/${runId}`);
}

/** GET ``/api/design-system/{kind}/{slug}/shotgun-runs`` — newest first. */
export async function listShotgunRuns(
  kind: BlockCodeKind,
  slug: string,
): Promise<PrototypeRun[]> {
  return designSystemFetcher<PrototypeRun[]>(
    `/${plural(kind)}/${slug}/shotgun-runs`,
  );
}

// ---------- Per-variant feedback ----------

export interface SubmitFeedbackInput {
  vote?: PrototypeVote | null;
  rank?: number | null;
  comment?: string | null;
}

/**
 * POST ``/api/design-system/prototypes/{prototype_id}/feedback`` — upsert
 * the current user's verdict on a single variant. Requires per-user
 * Better Auth identity; shared service token will 403.
 */
export async function submitPrototypeFeedback(
  prototypeId: string,
  body: SubmitFeedbackInput,
): Promise<PrototypeFeedback> {
  return designSystemMutate<PrototypeFeedback>(
    "POST",
    `/prototypes/${prototypeId}/feedback`,
    body,
  );
}

/** GET ``/api/design-system/prototypes/{prototype_id}/feedback``. */
export async function listPrototypeFeedback(
  prototypeId: string,
): Promise<PrototypeFeedback[]> {
  return designSystemFetcher<PrototypeFeedback[]>(
    `/prototypes/${prototypeId}/feedback`,
  );
}

// ---------- Promote-to-canonical (NEURA-534) ----------

/**
 * PATCH ``/api/design-system/prototypes/{prototype_id}`` — flip the
 * given variant to ``is_live_rendition=true`` and demote any prior
 * canonical for the same block. Per-user gated; the shared service
 * token will 403.
 *
 * Returns the promoted row so the caller can swap optimistic SWR
 * cache without an extra GET.
 */
export async function promotePrototypeToCanonical(
  prototypeId: string,
): Promise<Prototype> {
  return designSystemMutate<Prototype>(
    "PATCH",
    `/prototypes/${prototypeId}`,
    { is_live_rendition: true },
  );
}

// ---------- SWR keys + hooks ----------

const swrDefaults: SWRConfiguration = {
  keepPreviousData: true,
  revalidateOnFocus: false,
  shouldRetryOnError: false,
};

export const shotgunKey = {
  run: (runId: string): readonly [string, string] =>
    ["shotgun:run", runId] as const,
  runs: (kind: BlockCodeKind, slug: string): readonly [string, string, string] =>
    ["shotgun:runs", kind, slug] as const,
  feedback: (prototypeId: string): readonly [string, string] =>
    ["shotgun:feedback", prototypeId] as const,
};

interface UseShotgunRunOptions {
  /** Override the polling cadence (ms). Default 2000ms while in-flight. */
  refreshInterval?: number;
}

const IN_FLIGHT_STATUSES = new Set(["pending", "running"]);

/**
 * Subscribe to a single shotgun run. Polls every 2s while the run is
 * ``pending`` or ``running`` and parks (refreshInterval: 0) once it
 * settles into ``completed`` / ``failed`` / ``cancelled``.
 */
export function useShotgunRun(
  runId: string | null | undefined,
  options: UseShotgunRunOptions = {},
) {
  const interval = options.refreshInterval ?? 2000;
  return useSWR<PrototypeRunWithVariants>(
    runId ? shotgunKey.run(runId) : null,
    () => getShotgunRun(runId as string),
    {
      ...swrDefaults,
      // SWR allows refreshInterval to be a function of the latest data.
      // We use that to gate polling on the run status.
      refreshInterval: (latest) =>
        latest && IN_FLIGHT_STATUSES.has(latest.status) ? interval : 0,
    },
  );
}

/** Subscribe to the historical list of shotgun runs for a block. */
export function useShotgunRuns(
  kind: BlockCodeKind | null | undefined,
  slug: string | null | undefined,
) {
  return useSWR<PrototypeRun[]>(
    kind && slug ? shotgunKey.runs(kind, slug) : null,
    () => listShotgunRuns(kind as BlockCodeKind, slug as string),
    swrDefaults,
  );
}
