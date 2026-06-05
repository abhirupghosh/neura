/**
 * Shotgun variant lightbox (NEURA-546).
 *
 * Click-to-expand viewer for a single variant in a shotgun run. Used
 * by both the right-rail Inspector Shotgun tab and the full-canvas
 * main stage, so the lightbox lives one level up from either grid in
 * ``frontend/src/components/design-system/shotgun/``.
 *
 * Layout:
 *
 *   ┌──────────────────────────────────────────────────────────────┐
 *   │                                              │ metadata side │
 *   │   [full image, max(90vh, fit) — dominant     │ panel (~300px)│
 *   │    ~3fr against the side rail's ~1fr]        │ · variant id  │
 *   │                                              │ · generation  │
 *   │   ◀  navigate prev / next  ▶                 │   params      │
 *   │                                              │ · feedback    │
 *   │                                              │ · Promote     │
 *   │                                              │ · Open raw    │
 *   └──────────────────────────────────────────────────────────────┘
 *
 * The image dominates the viewport (NEURA-549). The metadata panel is a
 * slim sticky side rail that can be collapsed entirely for a
 * full-bleed view via the toolbar toggle or the ``i`` keyboard
 * shortcut. On narrow viewports (< lg) the layout stacks vertically
 * with the image on top.
 *
 * Keyboard:
 *   - Esc        → close (handled by Radix Dialog).
 *   - ArrowLeft  → previous variant in ``variants``.
 *   - ArrowRight → next variant in ``variants``.
 *   - i          → toggle the details side panel.
 *   - Wraps at the ends so navigation is a closed loop.
 *
 * The lightbox is **stateless wrt feedback** — we don't try to edit
 * the comment / rank from inside the dialog. Those live on the
 * underlying variant card; the lightbox just summarises them so the
 * reviewer has the full picture in front of the big image. Keeping
 * the write surface single-sourced avoids two paths debouncing into
 * the same upsert.
 *
 * Promote and "Open raw image" are the only mutating actions inside
 * the lightbox. Promote calls the existing PATCH /prototypes/{id};
 * the open-raw link is a plain anchor in a new tab so users can
 * download or zoom in their browser's native viewer.
 */
"use client";

import {
  useCallback,
  useEffect,
  useEffectEvent,
  useMemo,
  useState,
} from "react";
import Image from "next/image";
import {
  ExternalLink,
  Loader2,
  PanelRightClose,
  PanelRightOpen,
  Star,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import {
  isAbsoluteAssetUrl,
  passthroughAssetImageLoader,
  rewriteAssetUrl,
} from "@/lib/design-system/asset-url";
import {
  promotePrototypeToCanonical,
  shotgunKey,
} from "@/lib/design-system/shotgun";
import { useSWRConfig } from "swr";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import type {
  Prototype,
  PrototypeFeedback,
} from "@/lib/design-system/types";

export interface ShotgunLightboxProps {
  /**
   * The full list of variants in the current shotgun run, in display
   * order. Keyboard nav loops through this list.
   */
  variants: Prototype[];
  /**
   * The currently-open variant id, or ``null`` when the lightbox is
   * closed. Driving open/close through this prop (rather than an
   * internal ``open`` flag) lets the parent decide which card opens
   * the dialog and survive remounts of the grid.
   */
  activeId: string | null;
  /** Called when the active variant changes (arrow keys) or closes (Esc / X). */
  onActiveIdChange: (next: string | null) => void;
  /** Run id — needed to invalidate the run cache after a Promote. */
  runId: string;
  /** Feedback rows keyed by prototype id (same shape as on the run). */
  feedbackByPrototype: Record<string, PrototypeFeedback[]>;
  /**
   * Whether the active variant is the canonical for its block. The
   * parent supplies this so we don't have to re-derive — keeps the
   * lightbox usable from both right-rail and main-canvas mounts.
   */
  isCanonical?: boolean;
}

interface FeedbackSummary {
  up: number;
  down: number;
  comments: PrototypeFeedback[];
  rankCounts: Map<number, number>;
}

function summarize(feedback: PrototypeFeedback[]): FeedbackSummary {
  let up = 0;
  let down = 0;
  const comments: PrototypeFeedback[] = [];
  const rankCounts = new Map<number, number>();
  for (const f of feedback) {
    if (f.vote === "thumbs_up") up += 1;
    else if (f.vote === "thumbs_down") down += 1;
    if (f.comment && f.comment.trim() !== "") comments.push(f);
    if (f.rank != null && Number.isFinite(f.rank)) {
      rankCounts.set(f.rank, (rankCounts.get(f.rank) ?? 0) + 1);
    }
  }
  return { up, down, comments, rankCounts };
}

export function ShotgunLightbox({
  variants,
  activeId,
  onActiveIdChange,
  runId,
  feedbackByPrototype,
  isCanonical = false,
}: ShotgunLightboxProps) {
  const { mutate } = useSWRConfig();

  const activeIndex = useMemo(() => {
    if (!activeId) return -1;
    return variants.findIndex((v) => v.id === activeId);
  }, [activeId, variants]);

  const variant = activeIndex >= 0 ? variants[activeIndex] : null;

  const onPrev = useCallback(() => {
    if (variants.length === 0) return;
    if (activeIndex < 0) return;
    const next = (activeIndex - 1 + variants.length) % variants.length;
    onActiveIdChange(variants[next].id);
  }, [activeIndex, onActiveIdChange, variants]);

  const onNext = useCallback(() => {
    if (variants.length === 0) return;
    if (activeIndex < 0) return;
    const next = (activeIndex + 1) % variants.length;
    onActiveIdChange(variants[next].id);
  }, [activeIndex, onActiveIdChange, variants]);

  // Show / hide the metadata side panel. Defaults to visible — the
  // reviewer almost always wants the prompt + feedback summary in
  // sight on first open. Toggle button + ``i`` shortcut let them
  // collapse to a full-bleed image when they want to compare two
  // variants side-by-side or zoom into pixel-level detail.
  const [showDetails, setShowDetails] = useState(true);

  const onLightboxKeyDown = useEffectEvent((e: KeyboardEvent) => {
    // Don't hijack typing inside the details summary / future
    // inputs the lightbox may grow.
    const target = e.target as HTMLElement | null;
    if (
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.isContentEditable)
    ) {
      return;
    }
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      onPrev();
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      onNext();
    } else if (e.key === "i" || e.key === "I") {
      // Plain ``i`` toggles the side panel. Skip if a modifier is
      // held so we don't fight browser shortcuts (Cmd+I italics in
      // a future inline editor, etc).
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      e.preventDefault();
      setShowDetails((prev) => !prev);
    }
  });

  // Keyboard nav — bound only while the lightbox is open. Radix
  // Dialog handles Esc → close on its own; we only need Left/Right
  // and ``i`` for the details toggle (NEURA-549).
  useEffect(() => {
    if (!activeId) return;
    window.addEventListener("keydown", onLightboxKeyDown);
    return () => window.removeEventListener("keydown", onLightboxKeyDown);
  }, [activeId]);

  const [promoting, setPromoting] = useState(false);
  const [promoteError, setPromoteError] = useState<string | null>(null);

  const onPromote = useCallback(async () => {
    if (!variant) return;
    setPromoting(true);
    setPromoteError(null);
    try {
      await promotePrototypeToCanonical(variant.id);
      await mutate(shotgunKey.run(runId));
    } catch (err) {
      if (err instanceof DesignSystemFetchError) {
        if (err.status === 403) {
          setPromoteError("Sign in with a personal session to promote.");
        } else {
          setPromoteError(`Promote failed (${err.status}).`);
        }
      } else {
        setPromoteError("Network error during promote.");
      }
    } finally {
      setPromoting(false);
    }
  }, [mutate, runId, variant]);

  const onOpenChange = useCallback(
    (open: boolean) => {
      if (!open) onActiveIdChange(null);
    },
    [onActiveIdChange],
  );

  // Nothing to render if the parent hasn't opened the dialog.
  if (!variant) {
    return (
      <Dialog open={false} onOpenChange={onOpenChange}>
        {/*
         * Keeping the Dialog mounted with ``open={false}`` makes the
         * Radix portal stable across opens — avoids an inert/aria
         * flicker on the first expand.
         */}
        <DialogContent className="hidden" />
      </Dialog>
    );
  }

  const feedback = feedbackByPrototype[variant.id] ?? [];
  const summary = summarize(feedback);
  const resolvedSrc = rewriteAssetUrl(
    variant.thumbnail_url ?? variant.image_url,
  );
  const isAbsoluteImage = isAbsoluteAssetUrl(resolvedSrc);
  const rawImageSrc = rewriteAssetUrl(variant.image_url);
  const variantShort = variant.id.slice(0, 8);
  const runShort = runId.slice(0, 8);
  const promptParams = parsePromptParams(variant.prompt);

  return (
    <Dialog open={activeId === variant.id} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid={`shotgun-lightbox-${variant.id}`}
        data-image-dominant="true"
        data-details-open={showDetails ? "true" : "false"}
        className={cn(
          // Full-screen lightbox — overrides the default
          // ``max-w-lg`` / centered sizing on DialogContent. The image
          // pane gets ~75-80% of horizontal space (3fr against the
          // metadata's 1fr-but-clamped rail), matching NEURA-549. When
          // the side panel is collapsed (``i`` toggle), the image
          // takes the full grid width for a full-bleed view.
          "fixed top-[50%] left-[50%] grid h-[min(92vh,1000px)] w-[min(98vw,1600px)] max-w-none translate-x-[-50%] translate-y-[-50%]",
          "grid-cols-1 gap-0 overflow-hidden rounded-lg border bg-background p-0 shadow-2xl",
          showDetails
            ? "lg:grid-cols-[minmax(0,3fr)_minmax(280px,320px)]"
            : "lg:grid-cols-1",
        )}
      >
        <DialogTitle className="sr-only">
          Variant {variant.variant_index ?? "?"}, run {runShort}
        </DialogTitle>
        <DialogDescription className="sr-only">
          Full-size preview with metadata side panel. Use the left and
          right arrow keys to navigate between variants in this run, and
          Escape to close.
        </DialogDescription>

        <LightboxImagePane
          variant={variant}
          variants={variants}
          resolvedSrc={resolvedSrc}
          isAbsoluteImage={isAbsoluteImage}
          runShort={runShort}
          showDetails={showDetails}
          onToggleDetails={() => setShowDetails((prev) => !prev)}
          onPrev={onPrev}
          onNext={onNext}
        />

        <LightboxMetaPanel
          variant={variant}
          variants={variants}
          activeIndex={activeIndex}
          variantShort={variantShort}
          runShort={runShort}
          promptParams={promptParams}
          summary={summary}
          showDetails={showDetails}
          isCanonical={isCanonical}
          promoting={promoting}
          promoteError={promoteError}
          rawImageSrc={rawImageSrc}
          onPromote={onPromote}
        />
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// Extracted sub-components (same file — no new public exports)
// ---------------------------------------------------------------------------

interface LightboxImagePaneProps {
  variant: Prototype;
  variants: Prototype[];
  resolvedSrc: string | null | undefined;
  isAbsoluteImage: boolean;
  runShort: string;
  showDetails: boolean;
  onToggleDetails: () => void;
  onPrev: () => void;
  onNext: () => void;
}

function LightboxImagePane({
  variant,
  variants,
  resolvedSrc,
  isAbsoluteImage,
  runShort,
  showDetails,
  onToggleDetails,
  onPrev,
  onNext,
}: LightboxImagePaneProps) {
  return (
    <div className="relative flex min-h-0 items-center justify-center bg-muted/30 p-4">
      {/*
       * Details toggle — floats top-right of the image pane so it
       * stays accessible whether or not the side rail is open.
       * Press ``i`` from the keyboard for the same effect.
       */}
      <Button
        type="button"
        variant="outline"
        size="icon"
        onClick={onToggleDetails}
        aria-label={showDetails ? "Hide details" : "Show details"}
        aria-pressed={showDetails}
        title={showDetails ? "Hide details (i)" : "Show details (i)"}
        data-testid="shotgun-lightbox-toggle-details"
        data-details-open={showDetails ? "true" : "false"}
        className="absolute right-3 top-3 z-10 bg-background/85 backdrop-blur"
      >
        {showDetails ? (
          <PanelRightClose aria-hidden className="size-4" />
        ) : (
          <PanelRightOpen aria-hidden className="size-4" />
        )}
      </Button>
      {resolvedSrc ? (
        <div className="relative size-full min-h-[320px]">
          <Image
            src={resolvedSrc}
            alt={`Variant ${variant.variant_index ?? "?"} (run ${runShort})`}
            fill
            sizes="100vw"
            loader={isAbsoluteImage ? passthroughAssetImageLoader : undefined}
            unoptimized={isAbsoluteImage}
            className="object-contain"
            data-testid={`shotgun-lightbox-image-${variant.id}`}
          />
        </div>
      ) : (
        <div className="text-sm text-muted-foreground">no image</div>
      )}

      {variants.length > 1 ? (
        <>
          <Button
            type="button"
            variant="outline"
            size="icon"
            onClick={onPrev}
            aria-label="Previous variant"
            data-testid="shotgun-lightbox-prev"
            className="absolute left-3 top-1/2 -translate-y-1/2 bg-background/85 backdrop-blur"
          >
            <span aria-hidden>‹</span>
          </Button>
          <Button
            type="button"
            variant="outline"
            size="icon"
            onClick={onNext}
            aria-label="Next variant"
            data-testid="shotgun-lightbox-next"
            className="absolute right-3 top-1/2 -translate-y-1/2 bg-background/85 backdrop-blur"
          >
            <span aria-hidden>›</span>
          </Button>
        </>
      ) : null}
    </div>
  );
}

interface LightboxMetaPanelProps {
  variant: Prototype;
  variants: Prototype[];
  activeIndex: number;
  variantShort: string;
  runShort: string;
  promptParams: { seed: number | null };
  summary: FeedbackSummary;
  showDetails: boolean;
  isCanonical: boolean;
  promoting: boolean;
  promoteError: string | null;
  rawImageSrc: string | null | undefined;
  onPromote: () => Promise<void>;
}

function LightboxMetaPanel({
  variant,
  variants,
  activeIndex,
  variantShort,
  runShort,
  promptParams,
  summary,
  showDetails,
  isCanonical,
  promoting,
  promoteError,
  rawImageSrc,
  onPromote,
}: LightboxMetaPanelProps) {
  return (
    /* Metadata side panel — hidden when the user collapses
       details for a full-bleed image view (NEURA-549). */
    <aside
      data-testid={`shotgun-lightbox-meta-${variant.id}`}
      hidden={!showDetails}
      className={cn(
        "flex min-h-0 flex-col gap-4 overflow-y-auto border-t bg-card p-5 text-sm lg:border-l lg:border-t-0",
        !showDetails && "hidden",
      )}
    >
      <header className="flex flex-col gap-1">
        <h2 className="text-base font-semibold tracking-tight">
          Variant {variant.variant_index ?? "?"}
        </h2>
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
          <Badge
            variant="outline"
            className="font-mono text-[10px]"
            data-testid="shotgun-lightbox-id"
          >
            {variantShort}
          </Badge>
          <span className="text-muted-foreground">
            run <span className="font-mono">{runShort}</span>
          </span>
          <span className="ml-auto text-muted-foreground">
            {activeIndex + 1} / {variants.length}
          </span>
        </div>
      </header>

      <Section title="Generation">
        <KeyValue label="model" value={variant.model ?? "Not set"} />
        <KeyValue label="source" value={variant.source} />
        {promptParams.seed != null ? (
          <KeyValue label="seed" value={String(promptParams.seed)} mono />
        ) : null}
        {variant.prompt ? (
          <details className="text-[12px]">
            <summary className="cursor-pointer select-none text-muted-foreground">
              prompt
            </summary>
            <p
              className="mt-1 whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-muted-foreground"
              data-testid="shotgun-lightbox-prompt"
            >
              {variant.prompt}
            </p>
          </details>
        ) : (
          <KeyValue label="prompt" value="Not set" />
        )}
      </Section>

      <Section title="Feedback">
        <div className="flex items-center gap-3 text-[12px]">
          <span data-testid="shotgun-lightbox-up">
            <span className="font-mono">{summary.up}</span>{" "}
            <span className="text-muted-foreground">👍</span>
          </span>
          <span data-testid="shotgun-lightbox-down">
            <span className="font-mono">{summary.down}</span>{" "}
            <span className="text-muted-foreground">👎</span>
          </span>
          {summary.rankCounts.size > 0 ? (
            <span className="text-muted-foreground">
              rank{" "}
              <span
                className="font-mono text-foreground"
                data-testid="shotgun-lightbox-rank-summary"
              >
                {[...summary.rankCounts.entries()]
                  .toSorted((a, b) => a[0] - b[0])
                  .map(([rank, count]) =>
                    count > 1 ? `${rank}×${count}` : `${rank}`,
                  )
                  .join(", ")}
              </span>
            </span>
          ) : null}
        </div>
        {summary.comments.length > 0 ? (
          <ul
            className="flex flex-col gap-1.5 text-[12px]"
            data-testid="shotgun-lightbox-comments"
          >
            {summary.comments.slice(0, 5).map((c) => (
              <li
                key={c.id}
                className="rounded border border-border/70 bg-muted/30 px-2 py-1.5"
              >
                <p className="whitespace-pre-wrap leading-snug">{c.comment}</p>
              </li>
            ))}
            {summary.comments.length > 5 ? (
              <li className="text-[10px] text-muted-foreground">
                +{summary.comments.length - 5} more
              </li>
            ) : null}
          </ul>
        ) : (
          <p className="text-[11px] italic text-muted-foreground">
            No comments yet.
          </p>
        )}
      </Section>

      <Section title="Prototype">
        <KeyValue label="prototype id" value={variant.id} mono small />
        {variant.created_at ? (
          <KeyValue
            label="created"
            value={new Date(variant.created_at).toLocaleString()}
          />
        ) : null}
      </Section>

      <div className="mt-auto flex flex-col gap-2 pt-2">
        {isCanonical ? (
          <p
            className="rounded border border-surface-success-border bg-surface-success px-2 py-1.5 text-[11px] text-surface-success-foreground"
            data-testid="shotgun-lightbox-canonical-flag"
          >
            Already canonical for this block.
          </p>
        ) : (
          <Button
            type="button"
            onClick={() => void onPromote()}
            disabled={promoting}
            data-testid="shotgun-lightbox-promote"
            className="gap-1.5"
          >
            {promoting ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Star className="size-3.5" />
            )}
            Promote to canonical
          </Button>
        )}
        {promoteError ? (
          <p
            className="rounded border border-destructive/40 bg-destructive/5 px-2 py-1 text-[11px] text-destructive"
            data-testid="shotgun-lightbox-promote-error"
          >
            {promoteError}
          </p>
        ) : null}
        {rawImageSrc ? (
          <a
            href={rawImageSrc}
            target="_blank"
            rel="noopener noreferrer"
            data-testid="shotgun-lightbox-open-raw"
            className="inline-flex items-center justify-center gap-1.5 rounded-md border bg-background px-3 py-1.5 text-[12px] font-medium text-foreground hover:bg-accent"
          >
            <ExternalLink className="size-3.5" />
            Open raw image
          </a>
        ) : null}
      </div>
    </aside>
  );
}

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="flex flex-col gap-1.5">
      <h3 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
        {title}
      </h3>
      {children}
    </section>
  );
}

function KeyValue({
  label,
  value,
  mono,
  small,
}: {
  label: string;
  value: string;
  mono?: boolean;
  small?: boolean;
}) {
  return (
    <div className="flex items-baseline gap-2 text-[12px]">
      <span className="min-w-[88px] text-[10px] uppercase tracking-wider text-muted-foreground">
        {label}
      </span>
      <span
        className={cn(
          "flex-1 break-all",
          mono && "font-mono",
          small && "text-[11px]",
        )}
      >
        {value}
      </span>
    </div>
  );
}

/**
 * Pull lightweight metadata out of the prompt string. The backend
 * doesn't (yet) surface a structured params blob on Prototype, but the
 * shotgun launch prepends a small ``[model=… seed=…]`` header when the
 * orchestrator records one. We tolerate its absence — every field is
 * optional and the lightbox only renders what's present.
 */
function parsePromptParams(prompt: string | null): { seed: number | null } {
  if (!prompt) return { seed: null };
  const seedMatch = prompt.match(/seed[=:\s]+(\d+)/i);
  return {
    seed: seedMatch ? Number(seedMatch[1]) : null,
  };
}
