/**
 * Shared "Open on desktop" placeholder used by the Graph and Table lenses
 * on narrow viewports. These lenses are dense, pointer/keyboard-driven
 * power-user surfaces that don't degrade gracefully to a phone — rather
 * than ship a broken experience, we render a friendly card that nudges
 * the user to either resize or jump to the Catalog grid (the canonical
 * mobile-friendly entry point).
 *
 * Phase 5, NEURA-507.
 */
"use client";

import Link from "next/link";
import type { LucideIcon } from "lucide-react";
import { ArrowRight, Monitor } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

interface MobileDesktopNoticeProps {
  /** Lens label, e.g. "Graph" or "Table". */
  lensLabel: string;
  /** Short reason rendered in the card description. */
  reason: string;
  /** Where to send the user as a mobile-friendly alternative. */
  alternativeHref: string;
  /** Human label for the alternative call-to-action. */
  alternativeLabel: string;
  /** Optional icon to lead the card with — defaults to a monitor glyph. */
  icon?: LucideIcon;
  /** Optional testid override; defaults to `mobile-desktop-notice`. */
  testId?: string;
}

export function MobileDesktopNotice({
  lensLabel,
  reason,
  alternativeHref,
  alternativeLabel,
  icon: Icon = Monitor,
  testId = "mobile-desktop-notice",
}: MobileDesktopNoticeProps) {
  return (
    <div
      data-testid={testId}
      className="flex w-full items-center justify-center px-4 py-6"
    >
      <Card className="max-w-md border-dashed">
        <CardHeader>
          <div className="flex items-center gap-2 text-muted-foreground">
            <Icon className="size-5" aria-hidden />
            <span className="text-xs uppercase tracking-wide">
              Open on desktop
            </span>
          </div>
          <CardTitle className="mt-2 text-lg">
            {lensLabel} is best on a wider screen
          </CardTitle>
          <CardDescription className="text-sm">{reason}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <Button asChild size="sm" className="w-full">
            <Link
              href={alternativeHref}
              data-testid={`${testId}-cta`}
              className="flex items-center justify-center gap-2"
            >
              {alternativeLabel}
              <ArrowRight className="size-4" aria-hidden />
            </Link>
          </Button>
          <p className="text-xs text-muted-foreground">
            Resize to a desktop viewport (≥{" "}
            {lensLabel === "Table" ? "768" : "1024"}
            px wide) to load the full {lensLabel.toLowerCase()} lens.
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
