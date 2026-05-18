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

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { rewriteAssetUrl } from "@/lib/design-system/asset-url";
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
  const initialMine = useMemo<PrototypeFeedback | null>(() => {
    // Best-effort: backend doesn't tag "is_mine"; assume the most
    // recently updated row is ours after we write. On first paint we
    // default to no selection — the user discovers their state by
    // clicking, which is fine for a per-user upsert API.
    return null;
  }, []);

  const [myVote, setMyVote] = useState<PrototypeVote | null>(
    initialMine?.vote ?? null,
  );
  const [myRank, setMyRank] = useState<string>(
    initialMine?.rank != null ? String(initialMine.rank) : "",
  );
  const [myComment, setMyComment] = useState<string>(
    initialMine?.comment ?? "",
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const flush = useCallback(
    async (body: {
      vote?: PrototypeVote | null;
      rank?: number | null;
      comment?: string | null;
    }) => {
      setSaving(true);
      setError(null);
      try {
        await submitPrototypeFeedback(variant.id, body);
        // Refresh the parent run so the feedback summary on this card
        // (and any sibling card) reflects the new total.
        await mutate(shotgunKey.run(runId));
      } catch (err) {
        if (err instanceof DesignSystemFetchError) {
          if (err.status === 401) {
            setError("Sign in to leave feedback.");
          } else if (err.status === 403) {
            setError(
              "Per-user auth required — this session is using the shared service token.",
            );
          } else {
            setError(`Feedback save failed (${err.status}).`);
          }
        } else {
          setError("Network error saving feedback.");
        }
      } finally {
        setSaving(false);
      }
    },
    [mutate, runId, variant.id],
  );

  // Vote toggle: click the same icon to clear.
  const onVote = useCallback(
    (vote: PrototypeVote) => {
      const next = myVote === vote ? null : vote;
      setMyVote(next);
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
      setMyComment(next);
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

  // Track image load lifecycle so we can swap between skeleton, image,
  // and "missing file" placeholder. Ephemeral container filesystems
  // (Railway redeploys) can wipe the bytes while the DB row survives —
  // a graceful error beats a silent blank box.
  const [imgState, setImgState] = useState<"loading" | "loaded" | "error">(
    "loading",
  );
  const rawSrc = variant.thumbnail_url ?? variant.image_url;
  const resolvedSrc = rewriteAssetUrl(rawSrc);
  // Reset the load state if the underlying URL changes (regenerate
  // overwrites the v<i>.png and the new bytes should re-trigger
  // skeleton → loaded).
  useEffect(() => {
    if (!resolvedSrc) return;
    setImgState("loading");
  }, [resolvedSrc]);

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
      <div
        role={onExpand ? "button" : undefined}
        tabIndex={onExpand ? 0 : undefined}
        onClick={onExpand ? () => onExpand(variant.id) : undefined}
        onKeyDown={
          onExpand
            ? (e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onExpand(variant.id);
                }
              }
            : undefined
        }
        aria-label={onExpand ? `Expand ${variantLabel}` : undefined}
        className={cn(
          "relative block w-full overflow-hidden rounded border bg-muted/40 text-left",
          onExpand &&
            "cursor-zoom-in transition hover:ring-2 hover:ring-primary/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary",
        )}
        data-testid={`shotgun-variant-image-${variant.id}`}
      >
        {resolvedSrc ? (
          <>
            {imgState === "loading" ? (
              <div
                aria-hidden
                className="absolute inset-0 min-h-[120px] animate-pulse bg-gradient-to-br from-muted/30 via-muted/60 to-muted/30"
                data-testid={`shotgun-variant-skeleton-${variant.id}`}
              />
            ) : null}
            {imgState !== "error" ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={resolvedSrc}
                alt={`${variantLabel} (run ${runShort})`}
                loading="lazy"
                decoding="async"
                width={1024}
                height={1024}
                onLoad={() => setImgState("loaded")}
                onError={() => setImgState("error")}
                className={cn(
                  "block h-auto w-full object-cover transition-opacity duration-200",
                  imgState === "loaded" ? "opacity-100" : "opacity-0",
                )}
              />
            ) : (
              <div
                className="flex min-h-[160px] flex-col items-center justify-center gap-1 px-3 text-center text-[10px] text-muted-foreground"
                data-testid={`shotgun-variant-missing-${variant.id}`}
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
        ) : (
          <div
            className="flex min-h-[160px] items-center justify-center text-[10px] text-muted-foreground"
            data-testid={`shotgun-variant-empty-${variant.id}`}
          >
            no image
          </div>
        )}
        {variant.variant_index != null ? (
          <Badge
            variant="outline"
            className="absolute left-1.5 top-1.5 bg-background/80 font-mono text-[10px]"
          >
            #{variant.variant_index}
          </Badge>
        ) : null}
      </div>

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
          <ThumbsUp className="h-3 w-3" />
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
          <ThumbsDown className="h-3 w-3" />
        </Button>
        <span className="font-mono text-[10px] text-muted-foreground">
          {down}
        </span>

        <label className="ml-auto flex items-center gap-1 text-[10px] uppercase tracking-wider text-muted-foreground">
          rank
          <Input
            type="number"
            value={myRank}
            min={1}
            onChange={(e) => setMyRank(e.target.value)}
            onBlur={onRankBlur}
            className={cn(
              "h-6 w-12 px-1.5 text-[11px] font-mono",
            )}
            data-testid={`shotgun-rank-${variant.id}`}
          />
        </label>

        {saving ? (
          <Loader2
            className="h-3 w-3 animate-spin text-muted-foreground"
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
