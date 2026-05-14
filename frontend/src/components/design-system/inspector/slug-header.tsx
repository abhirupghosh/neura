/**
 * Compact title bar above the detail layout: name, slug (mono +
 * copy), status badge, version, last-touched stamp. Lives above the
 * three-column grid so it stays visible while you tab through panes.
 */
"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowLeft, Check, Copy } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";

interface SlugHeaderProps {
  component: DSComponent | null | undefined;
  slug: string;
}

const STATUS_TONES: Record<BlockStatus, string> = {
  approved: "bg-emerald-500/15 text-emerald-700",
  proposed: "bg-amber-500/15 text-amber-700",
  draft: "bg-muted text-muted-foreground",
  rejected: "bg-red-500/15 text-red-700",
  deprecated: "bg-zinc-500/15 text-zinc-600",
};

export function SlugHeader({ component, slug }: SlugHeaderProps) {
  const [copied, setCopied] = useState(false);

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
        <ArrowLeft className="h-3 w-3" />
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
            <Check className="h-3 w-3 text-emerald-500" />
          ) : (
            <Copy className="h-3 w-3" />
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
      <div className="ml-auto flex items-center gap-2 text-[11px] text-muted-foreground">
        {component?.storybook_ref ? (
          <Button
            asChild
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[11px]"
          >
            <a
              href={component.storybook_ref}
              target="_blank"
              rel="noopener noreferrer"
            >
              Storybook
            </a>
          </Button>
        ) : null}
      </div>
    </div>
  );
}
