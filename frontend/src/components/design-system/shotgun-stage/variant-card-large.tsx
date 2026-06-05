/**
 * Large variant card — the hero unit of the Shotgun main stage.
 *
 * Width target ≥480px on desktop. The image is 16:9 (capped at 320px
 * tall) so the cards stay scannable in a 2-3 column grid without
 * collapsing into a wall of small thumbnails.
 *
 * Layout:
 *
 *   ┌────────────────────────────────────────────────────┐
 *   │  [16:9 image]                                       │
 *   ├────────────────────────────────────────────────────┤
 *   │  Variant 2  ·  prompt preview (line-clamp 2)        │
 *   │  …                                                  │
 *   │  [👍 3] [👎 0]   Rank: [ 1 ▾]   ☐ Use as base       │
 *   │  [Feedback textarea — autosave]                     │
 *   └────────────────────────────────────────────────────┘
 *
 * Feedback writes share the same upsert path as the original
 * ``VariantCard`` — autosave 600ms on the textarea, immediate flush
 * on vote / rank / "use as base" toggles. The 401/403 error surface
 * mirrors the small card so users get the same affordances on either
 * route.
 *
 * "Use as base" is a local-only toggle in this PR — the regenerate
 * CTA at the bottom of the main stage reads which variants are
 * checked and seeds them into ``parent_run_id`` (or the
 * ``focus_prompt`` later). Persisting the toggle is a follow-up.
 */
"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import Image from "next/image";
import { useSWRConfig } from "swr";
import { Loader2, Star, ThumbsDown, ThumbsUp } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import {
  shotgunKey,
  submitPrototypeFeedback,
} from "@/lib/design-system/shotgun";
import {
  passthroughAssetImageLoader,
  rewriteAssetUrl,
} from "@/lib/design-system/asset-url";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import type {
  Prototype,
  PrototypeFeedback,
  PrototypeVote,
} from "@/lib/design-system/types";

export interface VariantCardLargeProps {
  variant: Prototype;
  /** Run id used to invalidate the cached run after a feedback write. */
  runId: string;
  /** Latest feedback list for this variant (every reviewer). */
  feedback: PrototypeFeedback[];
  /** Whether this variant should seed a regenerate. */
  useAsBase: boolean;
  /** Toggle the "use as base" flag. */
  onToggleUseAsBase: (next: boolean) => void;
  /** Whether this variant is the current canonical for its block. */
  isCanonical: boolean;
  /** Promote handler — wired from the main stage. */
  onPromote: () => void;
  /** Whether a promote is in flight. */
  promoting: boolean;
  /**
   * NEURA-546: open the shared <ShotgunLightbox> for this variant.
   * Optional so this card still renders without a lightbox parent.
   */
  onExpand?: (variantId: string) => void;
}

function summarizeVotes(feedback: PrototypeFeedback[]): {
  up: number;
  down: number;
} {
  let up = 0;
  let down = 0;
  for (const f of feedback) {
    if (f.vote === "thumbs_up") up += 1;
    else if (f.vote === "thumbs_down") down += 1;
  }
  return { up, down };
}

// ---------------------------------------------------------------------------
// Feedback form state machine
// ---------------------------------------------------------------------------

interface FeedbackState {
  myVote: PrototypeVote | null;
  myRank: string;
  myComment: string;
  saving: boolean;
  error: string | null;
}

type FeedbackAction =
  | { type: "SET_VOTE"; vote: PrototypeVote | null }
  | { type: "SET_RANK"; rank: string }
  | { type: "SET_COMMENT"; comment: string }
  | { type: "SAVE_START" }
  | { type: "SAVE_SUCCESS" }
  | { type: "SAVE_ERROR"; error: string };

function feedbackReducer(
  state: FeedbackState,
  action: FeedbackAction,
): FeedbackState {
  switch (action.type) {
    case "SET_VOTE":
      return { ...state, myVote: action.vote };
    case "SET_RANK":
      return { ...state, myRank: action.rank };
    case "SET_COMMENT":
      return { ...state, myComment: action.comment };
    case "SAVE_START":
      return { ...state, saving: true, error: null };
    case "SAVE_SUCCESS":
      return { ...state, saving: false };
    case "SAVE_ERROR":
      return { ...state, saving: false, error: action.error };
    default:
      return state;
  }
}

const initialFeedbackState: FeedbackState = {
  myVote: null,
  myRank: "",
  myComment: "",
  saving: false,
  error: null,
};

// ---------------------------------------------------------------------------

export function VariantCardLarge({
  variant,
  runId,
  feedback,
  useAsBase,
  onToggleUseAsBase,
  isCanonical,
  onPromote,
  promoting,
  onExpand,
}: VariantCardLargeProps) {
  const { mutate } = useSWRConfig();

  // The current user's row isn't tagged in the response, so we start
  // with no local selection and let the user (re-)assert by clicking.
  // Same trade-off the small variant-card makes — see its docstring.
  const [{ myVote, myRank, myComment, saving, error }, dispatch] = useReducer(
    feedbackReducer,
    initialFeedbackState,
  );
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const flush = useCallback(
    async (body: {
      vote?: PrototypeVote | null;
      rank?: number | null;
      comment?: string | null;
    }) => {
      dispatch({ type: "SAVE_START" });
      try {
        await submitPrototypeFeedback(variant.id, body);
        await mutate(shotgunKey.run(runId));
        dispatch({ type: "SAVE_SUCCESS" });
      } catch (err) {
        if (err instanceof DesignSystemFetchError) {
          if (err.status === 401)
            dispatch({ type: "SAVE_ERROR", error: "Sign in to leave feedback." });
          else if (err.status === 403)
            dispatch({
              type: "SAVE_ERROR",
              error: "Per-user auth required — this session is using the shared service token.",
            });
          else
            dispatch({
              type: "SAVE_ERROR",
              error: `Feedback save failed (${err.status}).`,
            });
        } else {
          dispatch({ type: "SAVE_ERROR", error: "Network error saving feedback." });
        }
      }
    },
    [mutate, runId, variant.id],
  );

  const onVote = useCallback(
    (vote: PrototypeVote) => {
      const next = myVote === vote ? null : vote;
      dispatch({ type: "SET_VOTE", vote: next });
      const rankNum = myRank.trim() === "" ? null : Number(myRank);
      void flush({
        vote: next,
        rank: Number.isFinite(rankNum as number) ? (rankNum as number) : null,
        comment: myComment || null,
      });
    },
    [flush, myComment, myRank, myVote],
  );

  const onCommentChange = useCallback(
    (next: string) => {
      dispatch({ type: "SET_COMMENT", comment: next });
      if (debounceRef.current) clearTimeout(debounceRef.current);
      debounceRef.current = setTimeout(() => {
        const rankNum = myRank.trim() === "" ? null : Number(myRank);
        void flush({
          vote: myVote,
          rank: Number.isFinite(rankNum as number) ? (rankNum as number) : null,
          comment: next || null,
        });
      }, 600);
    },
    [flush, myRank, myVote],
  );

  const onRankBlur = useCallback(() => {
    const rankNum = myRank.trim() === "" ? null : Number(myRank);
    void flush({
      vote: myVote,
      rank: Number.isFinite(rankNum as number) ? (rankNum as number) : null,
      comment: myComment || null,
    });
  }, [flush, myComment, myRank, myVote]);

  // Cancel a pending debounced save when vote / rank changes — the
  // immediate flush in onVote / onRankBlur already includes the
  // latest comment, so we don't want the stale closure firing later.
  useEffect(() => {
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
  }, [myVote, myRank]);

  useEffect(
    () => () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    },
    [],
  );

  const { up, down } = summarizeVotes(feedback);

  const rawSrc = variant.thumbnail_url ?? variant.image_url;
  const resolvedSrc = rewriteAssetUrl(rawSrc);

  const variantLabel =
    variant.variant_index != null
      ? `Variant ${variant.variant_index}`
      : "Variant";
  const runShort = runId.slice(0, 8);

  return (
    <article
      className={cn(
        "flex flex-col gap-3 rounded-lg border bg-card p-4 shadow-sm transition-shadow",
        "hover:shadow-md",
        isCanonical && "ring-2 ring-surface-success-foreground/60",
      )}
      data-testid={`shotgun-stage-variant-${variant.id}`}
      data-variant-index={variant.variant_index ?? undefined}
      data-canonical={isCanonical ? "true" : "false"}
    >
      {/*
       * NEURA-546: drop ``aspect-video max-h-80`` — the main stage now
       * uses a masonry layout, so each card's image dictates its own
       * height. This grows the default rendition from a 320px-tall
       * 16:9 thumbnail to whatever the generated PNG actually is
       * (usually 1024x1024 or 1024x1536 → much bigger preview at
       * default canvas width). Skeleton + missing-image fallbacks
       * retain an explicit min-height so they show up before the
       * PNG resolves.
       */}
      <button
        type="button"
        disabled={!onExpand}
        onClick={onExpand ? () => onExpand(variant.id) : undefined}
        aria-label={onExpand ? `Expand ${variantLabel}` : undefined}
        className={cn(
          "relative overflow-hidden rounded-md border bg-muted/40",
          onExpand &&
            "cursor-zoom-in transition hover:ring-2 hover:ring-primary/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
        )}
        data-testid={`shotgun-stage-variant-image-${variant.id}`}
      >
        <VariantStageImage
          key={resolvedSrc ?? "empty"}
          src={resolvedSrc}
          alt={`${variantLabel} (run ${runShort})`}
        />
        {variant.variant_index != null ? (
          <Badge
            variant="outline"
            className="absolute left-2 top-2 bg-background/80 font-mono text-[10px]"
          >
            #{variant.variant_index}
          </Badge>
        ) : null}
        {isCanonical ? (
          <Badge
            data-testid={`shotgun-stage-canonical-badge-${variant.id}`}
            className="absolute right-2 top-2 bg-surface-success-foreground font-mono text-[10px] uppercase tracking-wider text-background"
          >
            <Star className="mr-1 size-2.5" />
            Canonical
          </Badge>
        ) : null}
      </button>

      {/* Header row — label + prompt preview. */}
      <header className="flex flex-col gap-1">
        <h3 className="text-sm font-semibold tracking-tight">{variantLabel}</h3>
        {variant.prompt ? (
          <p className="line-clamp-2 text-[12px] leading-snug text-muted-foreground">
            {variant.prompt}
          </p>
        ) : (
          <p className="text-[12px] italic text-muted-foreground/60">
            No prompt recorded for this variant.
          </p>
        )}
      </header>

      {/* Controls row — votes, rank, use-as-base. */}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant={myVote === "thumbs_up" ? "default" : "outline"}
          onClick={() => onVote("thumbs_up")}
          data-testid={`shotgun-stage-vote-up-${variant.id}`}
          aria-pressed={myVote === "thumbs_up"}
          aria-label="thumbs up"
          className="gap-1.5"
        >
          <ThumbsUp className="size-3.5" />
          <span className="font-mono text-[11px]">{up}</span>
        </Button>
        <Button
          type="button"
          size="sm"
          variant={myVote === "thumbs_down" ? "default" : "outline"}
          onClick={() => onVote("thumbs_down")}
          data-testid={`shotgun-stage-vote-down-${variant.id}`}
          aria-pressed={myVote === "thumbs_down"}
          aria-label="thumbs down"
          className="gap-1.5"
        >
          <ThumbsDown className="size-3.5" />
          <span className="font-mono text-[11px]">{down}</span>
        </Button>

        <label
          htmlFor={`shotgun-stage-rank-input-${variant.id}`}
          className="ml-2 flex items-center gap-1 text-[10px] uppercase tracking-wider text-muted-foreground"
        >
          rank
          <Input
            id={`shotgun-stage-rank-input-${variant.id}`}
            type="number"
            value={myRank}
            min={1}
            onChange={(e) => dispatch({ type: "SET_RANK", rank: e.target.value })}
            onBlur={onRankBlur}
            data-testid={`shotgun-stage-rank-${variant.id}`}
            className="h-7 w-14 px-1.5 font-mono text-[12px]"
          />
        </label>

        <label className="ml-auto flex cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground">
          <input
            type="checkbox"
            checked={useAsBase}
            onChange={(e) => onToggleUseAsBase(e.target.checked)}
            data-testid={`shotgun-stage-use-as-base-${variant.id}`}
            className="size-3.5 rounded border-input"
          />
          Use as base
        </label>

        {!isCanonical ? (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={onPromote}
            disabled={promoting}
            data-testid={`shotgun-stage-promote-${variant.id}`}
            className="gap-1.5 text-[11px]"
          >
            <Star className="size-3.5" />
            Promote
          </Button>
        ) : null}

        {saving ? (
          <Loader2
            className="size-3.5 animate-spin text-muted-foreground"
            data-testid={`shotgun-stage-saving-${variant.id}`}
          />
        ) : null}
      </div>

      <Textarea
        value={myComment}
        onChange={(e) => onCommentChange(e.target.value)}
        placeholder="What's wrong with this variant? (autosaves)"
        className="min-h-[64px] resize-y text-[12px]"
        data-testid={`shotgun-stage-comment-${variant.id}`}
        spellCheck={false}
      />

      {error ? (
        <p
          className="rounded border border-destructive/40 bg-destructive/5 px-2 py-1 text-[11px] text-destructive"
          data-testid={`shotgun-stage-error-${variant.id}`}
        >
          {error}
        </p>
      ) : null}
    </article>
  );
}

function VariantStageImage({
  src,
  alt,
}: {
  src: string | null | undefined;
  alt: string;
}) {
  const [imgState, setImgState] = useState<"loading" | "loaded" | "error">(
    "loading",
  );
  if (!src) {
    return (
      <div className="flex min-h-[260px] items-center justify-center text-[11px] text-muted-foreground">
        no image
      </div>
    );
  }

  return (
    <>
      {imgState === "loading" ? (
        <div
          aria-hidden
          className="absolute inset-0 min-h-[260px] animate-pulse bg-gradient-to-br from-muted/30 via-muted/60 to-muted/30"
        />
      ) : null}
      {imgState !== "error" ? (
        <Image
          src={src}
          alt={alt}
          loading="lazy"
          width={1024}
          height={1024}
          loader={passthroughAssetImageLoader}
          overrideSrc={src}
          unoptimized
          onLoad={() => setImgState("loaded")}
          onError={() => setImgState("error")}
          className={cn(
            "block h-auto w-full object-cover transition-opacity duration-200",
            imgState === "loaded" ? "opacity-100" : "opacity-0",
          )}
        />
      ) : (
        <div className="flex min-h-[260px] flex-col items-center justify-center gap-1 px-3 text-center text-[11px] text-muted-foreground">
          <span className="font-mono uppercase tracking-wider text-muted-foreground/70">
            image unavailable
          </span>
          <span className="text-muted-foreground/60">
            the generated PNG is no longer reachable
          </span>
        </div>
      )}
    </>
  );
}
