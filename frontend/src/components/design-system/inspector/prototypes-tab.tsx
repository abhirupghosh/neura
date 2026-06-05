/**
 * Prototypes tab — list of every prototype attached to this component,
 * live-rendition first, then by created_at desc. Each row has a stubbed
 * "Set canonical" button that fires a toast (write-back ships in v2).
 */
"use client";

import { useMemo } from "react";
import Image from "next/image";
import { Camera, Check } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  isAbsoluteAssetUrl,
  passthroughAssetImageLoader,
  rewriteAssetUrl,
} from "@/lib/design-system/asset-url";
import { cn } from "@/lib/utils";
import type { DSComponent, Prototype } from "@/lib/design-system/types";
import { useInspectorToast } from "./toast";

interface PrototypesTabProps {
  component: DSComponent;
  prototypes: Prototype[] | undefined;
}

export function PrototypesTab({ component, prototypes }: PrototypesTabProps) {
  const { showToast } = useInspectorToast();
  const sorted = useMemo(() => {
    if (!prototypes) return [];
    return prototypes.toSorted((a, b) => {
      if (a.is_live_rendition !== b.is_live_rendition) {
        return a.is_live_rendition ? -1 : 1;
      }
      return (b.created_at ?? "").localeCompare(a.created_at ?? "");
    });
  }, [prototypes]);

  if (!sorted || sorted.length === 0) {
    return (
      <div
        className="flex items-start gap-3 rounded-md border border-dashed bg-muted/30 p-4 text-sm"
        data-testid="inspector-tab-prototypes"
      >
        <Camera className="mt-0.5 size-4 text-muted-foreground" />
        <div className="flex flex-col gap-1">
          <p className="font-medium">No prototypes yet.</p>
          <p className="text-xs text-muted-foreground">
            Run the live-rendition pipeline or attach a screenshot to{" "}
            <code className="font-mono">{component.slug}</code>.
          </p>
        </div>
      </div>
    );
  }

  return (
    <ul
      className="flex flex-col gap-2"
      data-testid="inspector-tab-prototypes"
    >
      {sorted.map((p) => {
        const isCanonical = p.id === component.canonical_prototype_id;
        const imageSrc = rewriteAssetUrl(p.thumbnail_url ?? p.image_url);
        const isAbsoluteImage = isAbsoluteAssetUrl(imageSrc);
        return (
          <li
            key={p.id}
            className={cn(
              "flex items-center gap-3 rounded-md border bg-background p-2 text-sm",
              isCanonical && "ring-1 ring-primary/40",
            )}
          >
            <div
              className={cn(
                "relative h-12 w-16 shrink-0 overflow-hidden rounded border bg-muted/40",
              )}
            >
              {imageSrc ? (
                <Image
                  src={imageSrc}
                  alt={p.source}
                  fill
                  sizes="64px"
                  loader={isAbsoluteImage ? passthroughAssetImageLoader : undefined}
                  unoptimized={isAbsoluteImage}
                  className="object-contain"
                  loading="lazy"
                />
              ) : null}
            </div>
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge
                  variant="outline"
                  className="font-mono text-[10px] uppercase"
                >
                  {p.source}
                </Badge>
                {p.model ? (
                  <Badge
                    variant="outline"
                    className="font-mono text-[10px]"
                  >
                    {p.model}
                  </Badge>
                ) : null}
                {p.is_live_rendition ? (
                  <Badge className="bg-surface-success text-surface-success-foreground text-[10px] hover:bg-surface-success">
                    live rendition
                  </Badge>
                ) : null}
                {isCanonical ? (
                  <Badge className="bg-primary/15 text-primary text-[10px] hover:bg-primary/20">
                    canonical
                  </Badge>
                ) : null}
              </div>
              <p className="truncate text-[11px] text-muted-foreground">
                {p.notes ?? p.image_url}
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              variant={isCanonical ? "secondary" : "outline"}
              disabled={isCanonical}
              onClick={() =>
                showToast(
                  "Write-back coming in v2 (design_system_editor role).",
                  "info",
                )
              }
              className="shrink-0 text-[11px]"
              data-testid={`set-canonical-${p.id}`}
            >
              {isCanonical ? (
                <>
                  <Check className="mr-1 size-3" />
                  canonical
                </>
              ) : (
                "set canonical"
              )}
            </Button>
          </li>
        );
      })}
    </ul>
  );
}
