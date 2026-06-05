/**
 * One card in the shotgun variant grid. Renders the generated image plus
 * the current user's feedback controls — thumbs up/down, rank, comment.
 *
 * Feedback writes upsert through ``submitPrototypeFeedback`` and are
 * debounced by 600ms on text input. Vote / rank changes flush
 * immediately. The 401/403 surface mirrors the Phase 4 Code tab — the
 * same DesignSystemFetchError shape.
 */
"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import Image from "next/image";
import { useSWRConfig } from "swr";
import { Loader2, ThumbsDown, ThumbsUp } from "lucide-react";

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
  PrototypeFeedback,
  PrototypeVote,
  Prototype,
} from "@/lib/design-system/types";

interface VariantCardProps {
  variant: Prototype;
  /** Run id used to invalidate the run cache after a feedback write. */
  runId: string;
  /** Latest feedback list for this variant (all users — we filter ourselves). */
  feedback: PrototypeFeedback[];
  /**
   * NEURA-546: callback to open the shared <ShotgunLightbox> for this
   * variant. Optional so existing tests + stand-alone uses still
   * compile — when omitted, the image is just a static element.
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
// Reducer for VariantCard local feedback state
// ---------------------------------------------------------------------------

interface FeedbackState {
  myVote: PrototypeVote | null;
  myRank: string;
  myComment: string;
  saving: boolean;
  error: string | null;
}

type FeedbackAction =
  | { type: "set_vote"; vote: PrototypeVote | null }
  | { type: "set_rank"; rank: string }
  | { type: "set_comment"; comment: string }
  | { type: "save_start" }
  | { type: "save_ok" }
  | { type: "save_error"; error: string };

function feedbackReducer(
  state: FeedbackState,
  action: FeedbackAction,
): FeedbackState {
  switch (action.type) {
    case "set_vote":
      return { ...state, myVote: action.vote };
    case "set_rank":
      return { ...state, myRank: action.rank };
    case "set_comment":
      return { ...state, myComment: action.comment };
    case "save_start":
      return { ...state, saving: true, error: null };
    case "save_ok":
      return { ...state, saving: false };
    case "save_error":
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

export function VariantCard({
  variant,
  runId,
  feedback,
  onExpand,
}: VariantCardProps) {
  const { mutate } = useSWRConfig();

  // The current user's row is the most recent (server upserts per-user).
  // We don't have the active user email here, so we use "the only row I
  // can change" heuristic: feedback writes always echo back our row, and
  // the latest write is what we display. We store that locally so the
  // UI is instantly responsive.
  // Best-effort: backend doesn't tag "is_mine"; assume the most
  // recently updated row is ours after we write. On first paint we
  // default to no selection, the user discovers their state by clicking,
  // which is fine for a per-user upsert API.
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
      dispatch({ type: "save_start" });
      try {
        await submitPrototypeFeedback(variant.id, body);
        // Refresh the parent run so the feedback summary on this card
        // (and any sibling card) reflects the new total.
        await mutate(shotgunKey.run(runId));
        dispatch({ type: "save_ok" });
      } catch (err) {
        if (err instanceof DesignSystemFetchError) {
          if (err.status === 401) {
            dispatch({ type: "save_error", error: "Sign in to leave feedback." });
          } else if (err.status === 403) {
            dispatch({
              type: "save_error",
              error:
                "Per-user auth required — this session is using the shared service token.",
            });
          } else {
            dispatch({
              type: "save_error",
              error: `Feedback save failed (${err.status}).`,
            });
          }
        } else {
          dispatch({ type: "save_error", error: "Network error saving feedback." });
        }
      }
    },
    [mutate, runId, variant.id],
  );

  // Vote toggle: click the same icon to clear.
  const onVote = useCallback(
    (vote: PrototypeVote) => {
      const next = myVote === vote ? null : vote;
      dispatch({ type: "set_vote", vote: next });
      const rankNum = myRank.trim() === "" ? null : Number(myRank);
      void flush({
        vote: next,
        rank: Number.isFinite(rankNum as number) ? (rankNum as number) : null,
        comment: myComment || null,
      });
    },
    [flush, myComment, myRank, myVote],
  );

  // Debounced auto-save for the comment textarea.
  const onCommentChange = useCallback(
    (next: string) => {
      dispatch({ type: "set_comment", comment: next });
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

  // Rank input flushes on blur (cheaper than per-keystroke).
  const onRankBlur = useCallback(() => {
    const rankNum = myRank.trim() === "" ? null : Number(myRank);
    void flush({
      vote: myVote,
      rank: Number.isFinite(rankNum as number) ? (rankNum as number) : null,
      comment: myComment || null,
    });
  }, [flush, myComment, myRank, myVote]);

  // Cancel any pending debounced comment save the moment the user changes
  // their vote or rank. ``onCommentChange``'s setTimeout captures
  // ``myVote`` / ``myRank`` at scheduling time — if it fires after a vote
  // change it would clobber the fresh value with stale state. The
  // immediate ``onVote`` / ``onRankBlur`` flush already includes the
  // current comment, so dropping the pending timer is safe.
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
      ? `Variant #${variant.variant_index}`
      : "Variant";
  const runShort = runId.slice(0, 8);

  return (
    <article
      className="flex flex-col gap-2 rounded-md border bg-card p-2 text-xs"
      data-testid={`shotgun-variant-card-${variant.id}`}
    >
      {/*
       * NEURA-546: drop the forced ``aspect-square`` so the image
       * dictates the card's height — the masonry parent uses CSS
       * multi-column with ``break-inside-avoid``, which packs natural
       * heights tightly. When the parent supplies ``onExpand``, the
       * image becomes a button that opens the shared <ShotgunLightbox>;
       * the vote buttons / rank input / textarea below sit outside this
       * element, so no stopPropagation is required to keep them
       * working. We still keep a min-height so the skeleton gradient +
       * "no image" fallback render a visible block before the PNG
       * resolves.
       */}
      <button
        type="button"
        disabled={!onExpand}
        onClick={onExpand ? () => onExpand(variant.id) : undefined}
        aria-label={onExpand ? `Expand ${variantLabel}` : undefined}
        className={cn(
          "relative block w-full overflow-hidden rounded border bg-muted/40 text-left",
          onExpand &&
            "cursor-zoom-in transition hover:ring-2 hover:ring-primary/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
        )}
        data-testid={`shotgun-variant-image-${variant.id}`}
      >
        <VariantImage
          key={resolvedSrc ?? "empty"}
          src={resolvedSrc}
          alt={`${variantLabel} (run ${runShort})`}
          variantId={variant.id}
          minHeightClass="min-h-[160px]"
          skeletonMinHeightClass="min-h-[120px]"
        />
        {variant.variant_index != null ? (
          <Badge
            variant="outline"
            className="absolute left-1.5 top-1.5 bg-background/80 font-mono text-[10px]"
          >
            #{variant.variant_index}
          </Badge>
        ) : null}
      </button>

      {/*
       * NEURA-535: ``flex-wrap`` so the vote buttons + rank input shrink
       * onto two rows when the card lives in a narrow column (e.g. the
       * Inspector's right rail at <xl). Without it the row's min-content
       * width (~180px) exceeds the card width and forces horizontal
       * overflow upstream.
       */}
      <div className="flex flex-wrap items-center gap-1">
        <Button
          type="button"
          size="icon-xs"
          variant={myVote === "thumbs_up" ? "default" : "outline"}
          onClick={() => onVote("thumbs_up")}
          data-testid={`shotgun-vote-up-${variant.id}`}
          aria-pressed={myVote === "thumbs_up"}
          aria-label="thumbs up"
        >
          <ThumbsUp className="size-3" />
        </Button>
        <span className="font-mono text-[10px] text-muted-foreground">
          {up}
        </span>

        <Button
          type="button"
          size="icon-xs"
          variant={myVote === "thumbs_down" ? "default" : "outline"}
          onClick={() => onVote("thumbs_down")}
          data-testid={`shotgun-vote-down-${variant.id}`}
          aria-pressed={myVote === "thumbs_down"}
          aria-label="thumbs down"
        >
          <ThumbsDown className="size-3" />
        </Button>
        <span className="font-mono text-[10px] text-muted-foreground">
          {down}
        </span>

        <label
          htmlFor={`shotgun-rank-input-${variant.id}`}
          className="ml-auto flex items-center gap-1 text-[10px] uppercase tracking-wider text-muted-foreground"
        >
          rank
          <Input
            id={`shotgun-rank-input-${variant.id}`}
            type="number"
            value={myRank}
            min={1}
            onChange={(e) => dispatch({ type: "set_rank", rank: e.target.value })}
            onBlur={onRankBlur}
            className={cn(
              "h-6 w-12 px-1.5 text-[11px] font-mono",
            )}
            data-testid={`shotgun-rank-${variant.id}`}
          />
        </label>

        {saving ? (
          <Loader2
            className="size-3 animate-spin text-muted-foreground"
            data-testid={`shotgun-saving-${variant.id}`}
          />
        ) : null}
      </div>

      <Textarea
        value={myComment}
        onChange={(e) => onCommentChange(e.target.value)}
        placeholder="What's wrong with this variant?"
        className="min-h-[48px] resize-y text-[11px]"
        data-testid={`shotgun-comment-${variant.id}`}
        spellCheck={false}
      />

      {error ? (
        <p
          className="rounded border border-destructive/40 bg-destructive/5 px-2 py-1 text-[11px] text-destructive"
          data-testid={`shotgun-card-error-${variant.id}`}
        >
          {error}
        </p>
      ) : null}
    </article>
  );
}

function VariantImage({
  src,
  alt,
  variantId,
  minHeightClass,
  skeletonMinHeightClass,
}: {
  src: string | null | undefined;
  alt: string;
  variantId: string;
  minHeightClass: string;
  skeletonMinHeightClass: string;
}) {
  const [imgState, setImgState] = useState<"loading" | "loaded" | "error">(
    "loading",
  );
  if (!src) {
    return (
      <div
        className={cn(
          "flex items-center justify-center text-[10px] text-muted-foreground",
          minHeightClass,
        )}
        data-testid={`shotgun-variant-empty-${variantId}`}
      >
        no image
      </div>
    );
  }

  return (
    <>
      {imgState === "loading" ? (
        <div
          aria-hidden
          className={cn(
            "absolute inset-0 animate-pulse bg-gradient-to-br from-muted/30 via-muted/60 to-muted/30",
            skeletonMinHeightClass,
          )}
          data-testid={`shotgun-variant-skeleton-${variantId}`}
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
        <div
          className={cn(
            "flex flex-col items-center justify-center gap-1 px-3 text-center text-[10px] text-muted-foreground",
            minHeightClass,
          )}
          data-testid={`shotgun-variant-missing-${variantId}`}
        >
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
