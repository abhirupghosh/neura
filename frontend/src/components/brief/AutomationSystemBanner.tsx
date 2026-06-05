"use client";

import { AlertTriangle } from "lucide-react";

/**
 * Inline banner for ``finish_reason='automation_system'`` messages.
 *
 * Persisted as ``role='user'`` rows for transport reasons (the
 * corrective system message that fires on strike-1 brief-validation
 * failure), but conceptually system content. We render them as a
 * subdued amber banner inside the thread so the user can see *why*
 * the brief retried without being confused that they sent the message
 * themselves.
 */
export function AutomationSystemBanner({ content }: { content: string }) {
  return (
    <div
      data-testid="automation-system-banner"
      className="mx-auto flex max-w-3xl items-start gap-2 rounded-md border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs text-surface-warning-foreground"
    >
      <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      <div className="leading-relaxed">
        <span className="font-medium">Automation retry</span>{" "}
        <span>- {content}</span>
      </div>
    </div>
  );
}
