/**
 * Mobile carousel, one variant per screen, CSS scroll-snap based.
 *
 * Used at viewport widths < 768px. Each variant occupies a full
 * viewport slide. Page indicators sit at the top; a always-visible
 * drawer handle pokes up from the bottom so users know "feedback
 * lives here" without an extra explainer.
 *
 * No framer-motion / no Embla, the carousel is a plain horizontal
 * scroller with ``scroll-snap-type: x mandatory``. Swipes use the
 * native touch scroller. We mirror the visible slide back into the
 * ``slideIndex`` state with an ``IntersectionObserver`` so the page
 * indicator dots and the drawer's "current variant" header stay in
 * sync.
 *
 * The drawer is provided by ``vaul`` (already a frontend dep). On
 * open, the feedback textarea + vote buttons + promote CTA become
 * reachable; closed, the handle shows the variant's current vote.
 */
"use client";

import { useEffect, useRef, useState } from "react";
import Image from "next/image";
import { Drawer } from "vaul";
import {
  ChevronUp,
  Loader2,
  Star,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import {
  isAbsoluteAssetUrl,
  passthroughAssetImageLoader,
  rewriteAssetUrl,
} from "@/lib/design-system/asset-url";
import { submitPrototypeFeedback } from "@/lib/design-system/shotgun";
import type {
  Prototype,
  PrototypeFeedback,
  PrototypeVote,
} from "@/lib/design-system/types";

interface MobileCarouselProps {
  variants: Prototype[];
  feedbackByPrototype: Record<string, PrototypeFeedback[]>;
  canonicalId: string | null;
  /** Promote handler, main stage decides what to do with the active variant. */
  onPromote: (variantId: string) => void;
  promotingId: string | null;
}

export function MobileCarousel({
  variants,
  feedbackByPrototype,
  canonicalId,
  onPromote,
  promotingId,
}: MobileCarouselProps) {
  const trackRef = useRef<HTMLDivElement | null>(null);
  const slideRefs = useRef<Array<HTMLDivElement | null>>([]);
  const [activeIndex, setActiveIndex] = useState(0);

  // Track which slide is currently in view. IntersectionObserver fires
  // once per visibility transition so we keep CPU work minimal even on
  // long scrolls. Threshold of 0.5 means the slide that's at least half
  // visible "wins", works well with mandatory snap.
  useEffect(() => {
    const track = trackRef.current;
    if (!track) return;
    const obs = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting && e.intersectionRatio >= 0.5) {
            const idxAttr = e.target.getAttribute("data-slide-index");
            // react-doctor-disable-next-line react-doctor/no-adjust-state-on-prop-change -- IntersectionObserver subscription, not prop-derived state.
            if (idxAttr) setActiveIndex(Number(idxAttr));
          }
        }
      },
      { root: track, threshold: [0.5] },
    );
    for (const el of slideRefs.current) {
      // react-doctor-disable-next-line react-doctor/no-adjust-state-on-prop-change -- IntersectionObserver subscription, not prop-derived state.
      if (el) obs.observe(el);
    }
    return () => obs.disconnect();
  }, [variants.length]);

  if (variants.length === 0) {
    return (
      <div
        className="flex h-full items-center justify-center p-8 text-sm text-muted-foreground"
        data-testid="shotgun-mobile-empty"
      >
        No variants yet, the engine is still working.
      </div>
    );
  }

  const activeVariant = variants[activeIndex] ?? variants[0];

  return (
    <div
      data-testid="shotgun-mobile-carousel"
      className="relative flex h-full min-h-0 flex-col bg-background"
    >
      {/* Top pagination dots. */}
      <div
        data-testid="shotgun-mobile-pagination"
        className="flex items-center justify-center gap-1.5 border-b bg-card/40 px-4 py-2"
      >
        {variants.map((v, i) => (
          <button
            key={v.id}
            type="button"
            aria-label={`Go to variant ${i + 1}`}
            data-testid={`shotgun-mobile-dot-${i}`}
            data-active={i === activeIndex ? "true" : "false"}
            onClick={() => {
              const el = slideRefs.current[i];
              if (el)
                el.scrollIntoView({ behavior: "smooth", inline: "start" });
            }}
            className={cn(
              "size-2 rounded-full transition-all",
              i === activeIndex
                ? "w-6 bg-foreground"
                : "bg-muted-foreground/40",
            )}
          />
        ))}
        <span className="ml-2 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          {activeIndex + 1} / {variants.length}
        </span>
      </div>

      {/* Slide track. */}
      <div
        ref={trackRef}
        data-testid="shotgun-mobile-track"
        className="flex snap-x snap-mandatory overflow-x-auto overflow-y-hidden"
        style={{ scrollSnapType: "x mandatory" }}
      >
        {variants.map((v, i) => (
          <div
            key={v.id}
            ref={(el) => {
              slideRefs.current[i] = el;
            }}
            data-slide-index={i}
            data-testid={`shotgun-mobile-slide-${i}`}
            className="flex w-full shrink-0 snap-start flex-col items-stretch gap-3 p-4"
          >
            <MobileSlideImage variant={v} isCanonical={v.id === canonicalId} />
          </div>
        ))}
      </div>

      <BottomDrawer
        key={activeVariant.id}
        activeVariant={activeVariant}
        activeIndex={activeIndex}
        feedback={feedbackByPrototype[activeVariant.id] ?? []}
        onPromote={() => onPromote(activeVariant.id)}
        promoting={promotingId === activeVariant.id}
        isCanonical={activeVariant.id === canonicalId}
      />
    </div>
  );
}

function MobileSlideImage({
  variant,
  isCanonical,
}: {
  variant: Prototype;
  isCanonical: boolean;
}) {
  const rawSrc = variant.thumbnail_url ?? variant.image_url;
  const resolvedSrc = rewriteAssetUrl(rawSrc);
  const isAbsoluteImage = isAbsoluteAssetUrl(resolvedSrc);
  const [imgState, setImgState] = useState<"loading" | "loaded" | "error">(
    "loading",
  );
  // NOTE: the parent carousel keys this component on ``variant.id``,
  // so React fully unmounts + remounts when the active slide changes.
  // That gives us a fresh ``"loading"`` state on every variant switch
  // without the setState-in-effect dance the larger variant card uses.

  return (
    <div className="relative flex-1 overflow-hidden rounded-md border bg-muted/40">
      {resolvedSrc ? (
        <>
          {imgState === "loading" ? (
            <div
              aria-hidden
              className="absolute inset-0 animate-pulse bg-gradient-to-br from-muted/30 via-muted/60 to-muted/30"
            />
          ) : null}
          {imgState !== "error" ? (
            <Image
              src={resolvedSrc}
              alt={
                variant.variant_index != null
                  ? `Variant ${variant.variant_index}`
                  : "Variant"
              }
              fill
              sizes="100vw"
              loader={isAbsoluteImage ? passthroughAssetImageLoader : undefined}
              unoptimized={isAbsoluteImage}
              loading="lazy"
              decoding="async"
              onLoad={() => setImgState("loaded")}
              onError={() => setImgState("error")}
              className={cn(
                "object-contain transition-opacity duration-200",
                imgState === "loaded" ? "opacity-100" : "opacity-0",
              )}
            />
          ) : (
            <div className="absolute inset-0 flex items-center justify-center text-[11px] text-muted-foreground">
              image unavailable
            </div>
          )}
        </>
      ) : (
        <div className="absolute inset-0 flex items-center justify-center text-[11px] text-muted-foreground">
          no image
        </div>
      )}
      {variant.variant_index != null ? (
        <Badge
          variant="outline"
          className="absolute left-2 top-2 bg-background/80 font-mono text-[10px]"
        >
          #{variant.variant_index}
        </Badge>
      ) : null}
      {isCanonical ? (
        <Badge className="absolute right-2 top-2 bg-surface-success-foreground font-mono text-[10px] uppercase tracking-wider text-background">
          <Star className="mr-1 size-2.5" />
          Canonical
        </Badge>
      ) : null}
    </div>
  );
}

interface BottomDrawerProps {
  activeVariant: Prototype;
  activeIndex: number;
  feedback: PrototypeFeedback[];
  onPromote: () => void;
  promoting: boolean;
  isCanonical: boolean;
}

function BottomDrawer({
  activeVariant,
  activeIndex,
  feedback,
  onPromote,
  promoting,
  isCanonical,
}: BottomDrawerProps) {
  const [open, setOpen] = useState(false);
  const [myVote, setMyVote] = useState<PrototypeVote | null>(null);
  const [myComment, setMyComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const ups = feedback.filter((f) => f.vote === "thumbs_up").length;
  const downs = feedback.filter((f) => f.vote === "thumbs_down").length;

  const flush = async (next: {
    vote?: PrototypeVote | null;
    comment?: string | null;
  }) => {
    setSaving(true);
    setError(null);
    try {
      await submitPrototypeFeedback(activeVariant.id, next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  const onVote = (vote: PrototypeVote) => {
    const next = myVote === vote ? null : vote;
    setMyVote(next);
    void flush({ vote: next, comment: myComment || null });
  };

  return (
    <Drawer.Root open={open} onOpenChange={setOpen}>
      <Drawer.Trigger asChild>
        <button
          type="button"
          data-testid="shotgun-mobile-drawer-handle"
          data-drawer-open={open ? "true" : "false"}
          className="flex w-full items-center justify-between gap-2 border-t bg-card px-4 py-3 text-left"
        >
          <div className="flex items-center gap-2">
            <span
              className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground"
              data-testid="shotgun-mobile-drawer-variant-label"
            >
              Variant {activeIndex + 1}
            </span>
            <Badge variant="outline" className="font-mono text-[10px]">
              👍 {ups}
            </Badge>
            <Badge variant="outline" className="font-mono text-[10px]">
              👎 {downs}
            </Badge>
          </div>
          <ChevronUp className="size-4 text-muted-foreground" />
        </button>
      </Drawer.Trigger>
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Drawer.Content
          data-testid="shotgun-mobile-drawer-content"
          className="fixed inset-x-0 bottom-0 z-50 flex max-h-[80vh] flex-col rounded-t-xl border-t bg-card p-4 outline-none"
        >
          <Drawer.Title className="sr-only">
            Feedback for variant {activeIndex + 1}
          </Drawer.Title>
          <div className="mx-auto mb-3 h-1.5 w-12 rounded-full bg-muted-foreground/30" />

          <div className="mb-3 flex items-center gap-2">
            <h3 className="text-sm font-semibold tracking-tight">
              Variant {activeIndex + 1}
            </h3>
            {isCanonical ? (
              <Badge className="bg-surface-success-foreground font-mono text-[10px] uppercase tracking-wider text-background">
                Canonical
              </Badge>
            ) : null}
          </div>

          <div className="mb-3 flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              variant={myVote === "thumbs_up" ? "default" : "outline"}
              onClick={() => onVote("thumbs_up")}
              data-testid="shotgun-mobile-drawer-vote-up"
              aria-label="thumbs up"
              className="gap-1.5"
            >
              <ThumbsUp className="size-4" />
              <span className="font-mono text-[11px]">{ups}</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant={myVote === "thumbs_down" ? "default" : "outline"}
              onClick={() => onVote("thumbs_down")}
              data-testid="shotgun-mobile-drawer-vote-down"
              aria-label="thumbs down"
              className="gap-1.5"
            >
              <ThumbsDown className="size-4" />
              <span className="font-mono text-[11px]">{downs}</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="default"
              onClick={onPromote}
              disabled={promoting || isCanonical}
              data-testid="shotgun-mobile-drawer-promote"
              className="ml-auto gap-1.5"
            >
              {promoting ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <Star className="size-3.5" />
              )}
              {isCanonical ? "Canonical" : "Promote"}
            </Button>
          </div>

          <Textarea
            data-testid="shotgun-mobile-drawer-feedback"
            value={myComment}
            onChange={(e) => setMyComment(e.target.value)}
            onBlur={() => void flush({ vote: myVote, comment: myComment || null })}
            placeholder="What would you change?"
            className="min-h-[120px] text-[13px]"
            spellCheck={false}
          />
          {saving ? (
            <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
              <Loader2 className="size-3 animate-spin" />
              Saving…
            </p>
          ) : null}
          {error ? (
            <p
              data-testid="shotgun-mobile-drawer-error"
              className="mt-2 rounded border border-destructive/40 bg-destructive/5 px-2 py-1 text-[11px] text-destructive"
            >
              {error}
            </p>
          ) : null}
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
