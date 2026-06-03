/**
 * Embedded Storybook resource tab.
 *
 * Renders a single component's Storybook story inside the workbench
 * (the "Open in Storybook" primary action from NEURA-547). The user
 * stays in the Neura tab and gets a Chromatic-flavoured side-by-side
 * view; the secondary "Open in Chromatic" affordance pops the
 * canonical docs URL in a new tab.
 *
 * Layout:
 *   ┌─ toolbar ─────────────────────────────────────────────┐
 *   │  story · ui-button--primary   ⟳ refresh  ↗ Chromatic │
 *   ├──────────────────────────────────────────────────────┤
 *   │                                                       │
 *   │            (iframe, full remaining height)            │
 *   │                                                       │
 *   └───────────────────────────────────────────────────────┘
 *
 * Fallback states:
 *   - Loading component metadata     → "Loading <slug>…"
 *   - Component fetch error          → red error tile
 *   - No storybook_url configured    → notice w/ env-var name
 *   - No story id resolvable         → notice w/ how to set ref
 */
"use client";

import { useState } from "react";
import { ExternalLink, RotateCcw } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  useComponent,
  useDesignSystemConfig,
} from "@/lib/design-system/hooks";
import {
  buildStorybookCanonicalUrl,
  buildStorybookIframeUrl,
  resolveStoryId,
} from "@/components/design-system/inspector/storybook-id";

interface StorybookResourceTabProps {
  componentSlug: string;
}

export function StorybookResourceTab({ componentSlug }: StorybookResourceTabProps) {
  const { data: component, isLoading, error } = useComponent(componentSlug);
  const { data: config } = useDesignSystemConfig();
  // Bumping `nonce` forces the iframe to remount, which is how we
  // implement "refresh" without touching the parent surface.
  const [nonce, setNonce] = useState(0);

  const storybookUrl = config?.storybook_url ?? null;

  if (error) {
    return (
      <div className="m-3 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
        Failed to load <code className="font-mono">{componentSlug}</code>:{" "}
        {(error as Error).message}
      </div>
    );
  }

  if (isLoading || !component) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        Loading <code className="ml-1 font-mono">{componentSlug}</code>…
      </div>
    );
  }

  const storyId = resolveStoryId(component);
  const iframeUrl = buildStorybookIframeUrl(storybookUrl, storyId);
  const canonicalUrl = buildStorybookCanonicalUrl(storybookUrl, storyId);

  return (
    <div
      data-testid="storybook-resource-tab"
      className="flex h-full min-h-0 flex-col"
    >
      <div className="flex items-center gap-2 border-b bg-muted/30 px-3 py-2">
        {storyId ? (
          <Badge
            variant="outline"
            data-testid="storybook-resource-tab-story-id"
            className="font-mono text-[10px]"
          >
            story · {storyId}
          </Badge>
        ) : (
          <Badge
            variant="outline"
            className="font-mono text-[10px] text-muted-foreground"
          >
            no story id
          </Badge>
        )}

        <span className="text-[11px] text-muted-foreground">
          {component.name}
        </span>

        <div className="ml-auto flex items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[11px]"
            disabled={!iframeUrl}
            onClick={() => setNonce((n) => n + 1)}
            data-testid="storybook-resource-tab-refresh"
            aria-label="Refresh story"
            title="Refresh story"
          >
            <RotateCcw className="size-3" />
            <span className="hidden sm:inline">Refresh</span>
          </Button>

          {canonicalUrl ? (
            <Button
              asChild
              variant="ghost"
              size="sm"
              className="h-7 px-2 text-[11px]"
              data-testid="storybook-resource-tab-chromatic"
            >
              <a
                href={canonicalUrl}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="Open in Chromatic (new tab)"
                title="Open in Chromatic (new tab)"
              >
                <span className="hidden sm:inline">Open in Chromatic</span>
                <ExternalLink className="size-3" />
              </a>
            </Button>
          ) : null}
        </div>
      </div>

      <div className="relative flex-1 bg-background">
        {!storybookUrl ? (
          <Notice title="Storybook URL not configured">
            Set <code className="font-mono">DESIGN_SYSTEM_STORYBOOK_URL</code>{" "}
            on the backend to enable the embedded story view.
          </Notice>
        ) : !storyId ? (
          <Notice title="No story id available">
            Set{" "}
            <code className="font-mono">component.storybook_ref</code> in the
            design-system schema (use{" "}
            <code className="font-mono">?path=/story/&lt;id&gt;</code> or a
            bare story id like <code className="font-mono">ui-button--primary</code>).
          </Notice>
        ) : iframeUrl ? (
          <iframe
            key={`${iframeUrl}#${nonce}`}
            src={iframeUrl}
            title={`Storybook · ${component.name}`}
	            className="absolute inset-0 size-full"
	            loading="lazy"
            sandbox="allow-forms allow-popups allow-scripts"
	            data-testid="storybook-resource-tab-iframe"
	          />
        ) : (
          <Notice title="Couldn't build iframe URL">
            Story id resolved but the iframe URL came back empty. Check the
            value of{" "}
            <code className="font-mono">DESIGN_SYSTEM_STORYBOOK_URL</code>.
          </Notice>
        )}
      </div>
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
    <div className="m-3 flex flex-col items-start gap-1 rounded-md border border-dashed bg-muted/30 p-4 text-sm">
      <p className="font-medium">{title}</p>
      <p className="text-xs text-muted-foreground">{children}</p>
    </div>
  );
}
