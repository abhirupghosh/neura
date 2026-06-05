/**
 * Compact title bar above the detail layout: name, slug (mono +
 * copy), status badge, version, last-touched stamp. Lives above the
 * three-column grid so it stays visible while you tab through panes.
 */
"use client";

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { ArrowLeft, Check, Copy, ExternalLink } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useDesignSystemConfig } from "@/lib/design-system/hooks";
import { useWorkbenchTabs } from "@/lib/design-system/workbench-tabs";
import { cn } from "@/lib/utils";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";
import {
  buildStorybookCanonicalUrl,
  resolveStoryId,
} from "./storybook-id";

interface SlugHeaderProps {
  component: DSComponent | null | undefined;
  slug: string;
}

const STATUS_TONES: Record<BlockStatus, string> = {
  approved: "bg-surface-success text-surface-success-foreground",
  proposed: "bg-surface-warning text-surface-warning-foreground",
  draft: "bg-muted text-muted-foreground",
  rejected: "bg-surface-error text-surface-error-foreground",
  deprecated: "bg-muted text-muted-foreground",
};

export function SlugHeader({ component, slug }: SlugHeaderProps) {
  const [copied, setCopied] = useState(false);
  const { data: config } = useDesignSystemConfig();
  const { open: openWorkbenchTab } = useWorkbenchTabs("inspector");

  // NEURA-547: replace the raw `storybook_ref` <a> with a button that
  // opens the embedded Storybook workbench tab. The Chromatic icon
  // beside it carries the external pop-out.
  const storyId = useMemo(
    () => (component ? resolveStoryId(component) : null),
    [component],
  );
  const canonicalUrl = buildStorybookCanonicalUrl(
    config?.storybook_url,
    storyId,
  );
  const storybookDisabled = !storyId;
  const storybookDisabledReason = storybookDisabled
    ? "No story id available — set component.storybook_ref in the design-system schema"
    : null;

  const handleOpenStorybookTab = useCallback(() => {
    if (!component || storybookDisabled) return;
    openWorkbenchTab(
      {
        kind: "storybook",
        key: `sb:${component.slug}`,
        label: `${component.name} · Storybook`,
        componentSlug: component.slug,
      },
      { activate: true },
    );
  }, [openWorkbenchTab, component, storybookDisabled]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(slug);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard not available */
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-3 border-b px-4 py-2.5">
      <Link
        href="/design-system/inspector"
        className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-3" />
        Index
      </Link>
      <h1 className="text-base font-semibold tracking-tight">
        {component?.name ?? slug}
      </h1>
      <div className="flex items-center gap-1 rounded-md border bg-muted/40 px-1.5 py-0.5">
        <code className="font-mono text-[11px]">{slug}</code>
        <button
          type="button"
          onClick={handleCopy}
          aria-label="Copy slug"
          className="rounded p-0.5 text-muted-foreground hover:bg-background hover:text-foreground"
        >
          {copied ? (
            <Check className="size-3 text-surface-success-foreground" />
          ) : (
            <Copy className="size-3" />
          )}
        </button>
      </div>
      {component?.status ? (
        <Badge
          className={cn(
            "font-mono text-[10px] uppercase tracking-wider",
            STATUS_TONES[component.status],
          )}
        >
          {component.status}
        </Badge>
      ) : null}
      {component ? (
        <span className="font-mono text-[11px] text-muted-foreground">
          v{component.version}
        </span>
      ) : null}
      {component?.category ? (
        <Badge variant="outline" className="font-mono text-[10px]">
          {component.category}
        </Badge>
      ) : null}
      <div className="ml-auto flex items-center gap-1 text-[11px] text-muted-foreground">
        {component ? (
          <>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className={cn(
                "h-7 px-2 text-[11px]",
                storybookDisabled && "cursor-not-allowed opacity-50",
              )}
              disabled={storybookDisabled}
              onClick={handleOpenStorybookTab}
              data-testid="slug-header-storybook"
              aria-label="Open in Storybook"
              title={storybookDisabledReason ?? "Open in Storybook"}
            >
              Storybook
            </Button>
            {canonicalUrl ? (
              <Button
                asChild
                variant="ghost"
                size="sm"
                className="size-7 p-0 text-[11px]"
                data-testid="slug-header-chromatic"
              >
                <a
                  href={canonicalUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="Open in Chromatic (new tab)"
                  title="Open in Chromatic (new tab)"
                >
                  <ExternalLink className="size-3.5" />
                </a>
              </Button>
            ) : null}
          </>
        ) : null}
      </div>
    </div>
  );
}
