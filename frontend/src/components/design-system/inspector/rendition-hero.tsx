/**
 * Central "Rendition Hero" surface — the designer's primary visual
 * read on the component. Three tabs:
 *
 * 1. Image — canonical prototype image with a checkered backdrop.
 * 2. View live — Storybook iframe (lazy-mounted on tab activation).
 * 3. All prototypes — grid of every prototype; click → full-bleed dialog.
 */
"use client";

import { useCallback, useMemo, useState } from "react";
import Image from "next/image";
import { ExternalLink, ImageOff, Maximize2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  isAbsoluteAssetUrl,
  passthroughAssetImageLoader,
  rewriteAssetUrl,
} from "@/lib/design-system/asset-url";
import { useWorkbenchTabs } from "@/lib/design-system/workbench-tabs";
import { cn } from "@/lib/utils";
import type { DSComponent, Prototype } from "@/lib/design-system/types";
import {
  buildStorybookCanonicalUrl,
  buildStorybookIframeUrl,
  resolveStoryId,
} from "./storybook-id";

interface RenditionHeroProps {
  component: DSComponent;
  prototypes: Prototype[] | undefined;
  storybookUrl: string | null | undefined;
}

const CHECKER_BG =
  "bg-[conic-gradient(at_50%_50%,_#0000_25%,_currentColor_25%_50%,_#0000_50%_75%,_currentColor_75%)] bg-[length:24px_24px] text-muted-foreground/15";

function formatRelative(iso: string | null): string {
  if (!iso) return "unknown";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "unknown";
  const seconds = Math.floor((Date.now() - then) / 1000);
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

export function RenditionHero({
  component,
  prototypes,
  storybookUrl,
}: RenditionHeroProps) {
  const [tab, setTab] = useState<"image" | "live" | "prototypes">("image");
  const [openProto, setOpenProto] = useState<Prototype | null>(null);

  const canonical = useMemo(() => {
    if (!prototypes) return null;
    if (component.canonical_prototype_id) {
      const hit = prototypes.find(
        (p) => p.id === component.canonical_prototype_id,
      );
      if (hit) return hit;
    }
    return prototypes.find((p) => p.is_live_rendition) ?? prototypes[0] ?? null;
  }, [prototypes, component.canonical_prototype_id]);

  const storyId = useMemo(() => resolveStoryId(component), [component]);
  const iframeUrl = buildStorybookIframeUrl(storybookUrl, storyId);
  const canonicalUrl = buildStorybookCanonicalUrl(storybookUrl, storyId);
  const isMobile = useIsMobile();

  // NEURA-547: "Open in Storybook" now opens an embedded workbench tab
  // (kind: "storybook") instead of linking out to the raw
  // `storybook_ref` value, which was often a bare story id or a stale
  // localhost URL and went nowhere. The Chromatic external pop-out is
  // a separate secondary action below.
  const { open: openWorkbenchTab } = useWorkbenchTabs("inspector");
  const storybookDisabled = !storyId;
  const storybookDisabledReason = storybookDisabled
    ? "No story id available — set component.storybook_ref in the design-system schema"
    : null;
  const handleOpenStorybookTab = useCallback(() => {
    if (storybookDisabled) return;
    openWorkbenchTab(
      {
        kind: "storybook",
        key: `sb:${component.slug}`,
        label: `${component.name} · Storybook`,
        componentSlug: component.slug,
      },
      { activate: true },
    );
  }, [openWorkbenchTab, component.slug, component.name, storybookDisabled]);

  return (
    <div className="flex h-full min-h-0 flex-col rounded-lg border bg-card">
      <div className="flex items-center justify-between border-b px-4 py-2.5">
        <Tabs
          value={tab}
          onValueChange={(v) => setTab(v as typeof tab)}
          className="flex-1"
        >
          <div className="flex items-center justify-between gap-3">
            <TabsList variant="line">
              <TabsTrigger value="image" data-testid="hero-tab-image">
                Image
              </TabsTrigger>
              <TabsTrigger value="live" data-testid="hero-tab-live">
                View live
              </TabsTrigger>
              <TabsTrigger value="prototypes" data-testid="hero-tab-prototypes">
                All prototypes
                {prototypes && prototypes.length > 0 ? (
                  <span className="ml-1 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                    {prototypes.length}
                  </span>
                ) : null}
              </TabsTrigger>
            </TabsList>

            {/*
             * NEURA-547: primary "Open in Storybook" opens an embedded
             * workbench tab; the icon link beside it pops out to
             * Chromatic in a new tab.
             *
             * NEURA-533 items 11, 16: the inspector canvas header was
             * overflowing on narrow viewports because "Open in
             * Storybook" pushed the trailing tab off-screen. Below
             * `md` we collapse to the icon-only affordance; the
             * full label kicks back in at md+ where there's room.
             */}
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                onClick={handleOpenStorybookTab}
                disabled={storybookDisabled}
                aria-label="Open in Storybook"
                title={storybookDisabledReason ?? "Open in Storybook"}
                data-testid="rendition-hero-storybook-link"
                className={cn(
                  "flex items-center gap-1 rounded text-[11px] text-muted-foreground hover:text-foreground",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  storybookDisabled && "cursor-not-allowed opacity-50 hover:text-muted-foreground",
                )}
              >
                <span className="hidden md:inline">Open in Storybook</span>
                <ExternalLink className="size-3" />
              </button>
              {canonicalUrl ? (
                <a
                  href={canonicalUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="Open in Chromatic (new tab)"
                  title="Open in Chromatic (new tab)"
                  data-testid="rendition-hero-chromatic-link"
                  className="flex items-center gap-1 rounded p-1 text-[11px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <ExternalLink className="size-3" />
                </a>
              ) : null}
            </div>
          </div>

          <TabsContent value="image" className="mt-3">
            <ImagePane
              prototype={canonical}
              componentName={component.name}
            />
          </TabsContent>

          <TabsContent value="live" className="mt-3">
            <LivePane
              storybookUrl={storybookUrl}
              storyId={storyId}
              iframeUrl={iframeUrl}
              canonicalUrl={canonicalUrl}
              onOpenStorybookTab={handleOpenStorybookTab}
              storybookDisabled={storybookDisabled}
              isActive={tab === "live"}
              isMobile={isMobile}
              componentName={component.name}
              fallbackPrototype={canonical}
            />
          </TabsContent>

          <TabsContent value="prototypes" className="mt-3">
            <PrototypesPane
              prototypes={prototypes ?? []}
              onOpen={(p) => setOpenProto(p)}
            />
          </TabsContent>
        </Tabs>
      </div>

      <Dialog
        open={!!openProto}
        onOpenChange={(o) => !o && setOpenProto(null)}
      >
        <DialogContent className="max-w-4xl">
          <DialogHeader>
            <DialogTitle className="text-sm font-medium">
              <span className="font-mono text-xs text-muted-foreground">
                {openProto?.source} · {openProto?.model ?? "unknown model"}
              </span>
            </DialogTitle>
          </DialogHeader>
          {openProto ? (
            <PrototypeFillImage
              src={openProto.image_url}
              alt={openProto.notes ?? "prototype"}
              sizes="min(100vw, 896px)"
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function PrototypeFillImage({
  src,
  alt,
  sizes,
  loading = "lazy",
}: {
  src: string;
  alt: string;
  sizes: string;
  loading?: "eager" | "lazy";
}) {
  const resolvedSrc = rewriteAssetUrl(src);
  const isAbsoluteImage = isAbsoluteAssetUrl(resolvedSrc);

  return (
    <div
      className={cn(
        "relative aspect-[4/3] w-full overflow-hidden rounded-md",
        CHECKER_BG,
      )}
    >
      <Image
        src={resolvedSrc}
        alt={alt}
        fill
        sizes={sizes}
        loader={isAbsoluteImage ? passthroughAssetImageLoader : undefined}
        unoptimized={isAbsoluteImage}
        className="object-contain"
        loading={loading}
      />
    </div>
  );
}

function ImagePane({
  prototype,
  componentName,
}: {
  prototype: Prototype | null;
  componentName: string;
}) {
  if (!prototype || !prototype.image_url) {
    return (
      <div
        className={cn(
          "flex aspect-[16/9] w-full items-center justify-center rounded-md border border-dashed text-sm text-muted-foreground",
          CHECKER_BG,
        )}
      >
        <div className="flex flex-col items-center gap-2 rounded-md bg-background/80 px-4 py-3 text-center backdrop-blur">
          <ImageOff className="size-5" />
          <p>No canonical prototype yet for {componentName}.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <div
        className={cn(
          "relative w-full overflow-hidden rounded-md border",
          CHECKER_BG,
        )}
      >
        <div className="relative aspect-[16/9] w-full">
          <PrototypeImageFill
            src={prototype.image_url}
            alt={`${componentName} canonical prototype`}
            sizes="(max-width: 1024px) 100vw, 960px"
            loading="eager"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
        <Badge variant="outline" className="font-mono text-[10px]">
          {prototype.source}
        </Badge>
        {prototype.model ? (
          <Badge variant="outline" className="font-mono text-[10px]">
            {prototype.model}
          </Badge>
        ) : null}
        {prototype.is_live_rendition ? (
          <Badge className="bg-surface-success text-surface-success-foreground hover:bg-surface-success">
            live rendition
          </Badge>
        ) : null}
        <span className="ml-auto">updated {formatRelative(prototype.created_at)}</span>
      </div>
    </div>
  );
}

function PrototypeImageFill({
  src,
  alt,
  sizes,
  loading = "lazy",
}: {
  src: string;
  alt: string;
  sizes: string;
  loading?: "eager" | "lazy";
}) {
  const resolvedSrc = rewriteAssetUrl(src);
  const isAbsoluteImage = isAbsoluteAssetUrl(resolvedSrc);

  return (
    <Image
      src={resolvedSrc}
      alt={alt}
      fill
      sizes={sizes}
      loader={isAbsoluteImage ? passthroughAssetImageLoader : undefined}
      unoptimized={isAbsoluteImage}
      className="object-contain"
      loading={loading}
    />
  );
}

function LivePane({
  storybookUrl,
  storyId,
  iframeUrl,
  canonicalUrl,
  onOpenStorybookTab,
  storybookDisabled,
  isActive,
  isMobile,
  componentName,
  fallbackPrototype,
}: {
  storybookUrl: string | null | undefined;
  storyId: string | null;
  iframeUrl: string | null;
  canonicalUrl: string | null;
  onOpenStorybookTab: () => void;
  storybookDisabled: boolean;
  isActive: boolean;
  isMobile: boolean;
  componentName: string;
  fallbackPrototype: Prototype | null;
}) {
  const [errored, setErrored] = useState(false);

  if (!storybookUrl) {
    return (
      <Notice title="Storybook URL not configured">
        Set <code className="font-mono">DESIGN_SYSTEM_STORYBOOK_URL</code> on
        the backend to enable the live-rendition iframe.
      </Notice>
    );
  }
  if (!storyId) {
    return (
      <Notice title="No story mapping">
        Could not derive a Storybook story id for{" "}
        <strong>{componentName}</strong>. Add a{" "}
        <code className="font-mono">storybook_ref</code> with{" "}
        <code className="font-mono">?path=/story/&lt;id&gt;</code> on the
        component row.
      </Notice>
    );
  }

  // Phone (<md): never mount the Storybook iframe. Cross-origin iframes
  // are heavy, often impossible to interact with on touch, and bust
  // viewport zoom. Fall back to the canonical prototype image plus an
  // explicit "Open in Storybook" button (which opens the embedded
  // workbench tab) and a sibling Chromatic external link.
  if (isMobile) {
    return (
      <div
        data-testid="hero-storybook-mobile-fallback"
        className="flex flex-col gap-2"
      >
        {fallbackPrototype && fallbackPrototype.image_url ? (
          <div
            className={cn(
              "relative w-full overflow-hidden rounded-md border",
              CHECKER_BG,
            )}
          >
            <div className="relative aspect-[16/9] w-full">
              <PrototypeImageFill
                src={fallbackPrototype.image_url}
                alt={`${componentName} canonical prototype`}
                sizes="100vw"
                loading="lazy"
              />
            </div>
          </div>
        ) : (
          <div
            className={cn(
              "flex aspect-[16/9] w-full items-center justify-center rounded-md border border-dashed text-sm text-muted-foreground",
              CHECKER_BG,
            )}
          >
            <div className="flex flex-col items-center gap-2 rounded-md bg-background/80 px-4 py-3 text-center backdrop-blur">
              <ImageOff className="size-5" />
              <p>No canonical prototype to preview.</p>
            </div>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
          <Badge variant="outline" className="font-mono text-[10px]">
            story · {storyId}
          </Badge>
          <span className="ml-auto">
            Live preview is desktop-only. Open the story directly:
          </span>
        </div>
        <div className="flex items-center gap-2 self-end">
          <button
            type="button"
            onClick={onOpenStorybookTab}
            disabled={storybookDisabled}
            data-testid="hero-storybook-open-link"
            aria-label="Open in Storybook"
            title={
              storybookDisabled
                ? "No story id available — set component.storybook_ref in the design-system schema"
                : "Open in Storybook"
            }
            className={cn(
              "inline-flex w-fit items-center gap-1 rounded-md border bg-background px-2.5 py-1 text-[12px] font-medium hover:bg-muted",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              storybookDisabled && "cursor-not-allowed opacity-50 hover:bg-background",
            )}
          >
            Open in Storybook
            <ExternalLink className="size-3.5" />
          </button>
          {canonicalUrl ? (
            <a
              href={canonicalUrl}
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hero-chromatic-open-link"
              aria-label="Open in Chromatic (new tab)"
              title="Open in Chromatic (new tab)"
              className="inline-flex w-fit items-center gap-1 rounded-md border bg-background px-2.5 py-1 text-[12px] font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <ExternalLink className="size-3.5" />
            </a>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="relative w-full overflow-hidden rounded-md border bg-background">
        <div className="relative aspect-[16/9] w-full">
          {isActive && !errored && iframeUrl ? (
            <iframe
              key={iframeUrl}
              src={iframeUrl}
              title={`Storybook · ${componentName}`}
              className="absolute inset-0 size-full"
              loading="lazy"
              sandbox="allow-forms allow-popups allow-scripts"
              onError={() => setErrored(true)}
              data-testid="hero-storybook-iframe"
            />
          ) : (
            <div className="absolute inset-0 flex items-center justify-center text-xs text-muted-foreground">
              {errored ? "Iframe failed to load." : "Loading story…"}
            </div>
          )}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
        <Badge variant="outline" className="font-mono text-[10px]">
          story · {storyId}
        </Badge>
        <a
          href={iframeUrl ?? "#"}
          target="_blank"
          rel="noopener noreferrer"
          className="ml-auto flex items-center gap-1 hover:text-foreground"
        >
          Open in new tab
          <ExternalLink className="size-3" />
        </a>
      </div>
    </div>
  );
}

function PrototypesPane({
  prototypes,
  onOpen,
}: {
  prototypes: Prototype[];
  onOpen: (p: Prototype) => void;
}) {
  if (prototypes.length === 0) {
    return (
      <Notice title="No prototypes yet">
        Render one with the live-rendition pipeline or attach a screenshot.
      </Notice>
    );
  }
  const sorted = prototypes.toSorted((a, b) => {
    if (a.is_live_rendition !== b.is_live_rendition) {
      return a.is_live_rendition ? -1 : 1;
    }
    return (b.created_at ?? "").localeCompare(a.created_at ?? "");
  });
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
      {sorted.map((p) => (
        <button
          key={p.id}
          type="button"
          onClick={() => onOpen(p)}
          className={cn(
            "group flex flex-col gap-1.5 rounded-md border bg-background p-1.5 text-left hover:shadow-md",
            CHECKER_BG.replace("text-muted-foreground/15", "text-muted-foreground/10"),
          )}
        >
          <div className="relative aspect-[4/3] w-full overflow-hidden rounded">
            {p.image_url ? (
              <PrototypeImageFill
                src={p.thumbnail_url ?? p.image_url}
                alt={p.source}
                sizes="(max-width: 640px) 50vw, 220px"
                loading="lazy"
              />
            ) : (
              <div className="absolute inset-0 flex items-center justify-center text-xs text-muted-foreground">
                no image
              </div>
            )}
            <div className="pointer-events-none absolute inset-0 flex items-end justify-end p-1.5 opacity-0 group-hover:opacity-100">
              <Maximize2 className="size-3.5 text-foreground" />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1 px-1 pb-0.5">
            <Badge
              variant="outline"
              className="font-mono text-[9px] uppercase"
            >
              {p.source}
            </Badge>
            {p.is_live_rendition ? (
              <Badge className="bg-surface-success text-surface-success-foreground text-[9px] hover:bg-surface-success">
                live
              </Badge>
            ) : null}
            <span className="ml-auto font-mono text-[10px] text-muted-foreground">
              {formatRelative(p.created_at)}
            </span>
          </div>
        </button>
      ))}
    </div>
  );
}

function Notice({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-start gap-1 rounded-md border border-dashed bg-muted/30 p-4 text-sm">
      <p className="font-medium">{title}</p>
      <p className="text-xs text-muted-foreground">{children}</p>
    </div>
  );
}
