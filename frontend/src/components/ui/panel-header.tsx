import * as React from "react";

import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

export interface PanelHeaderProps {
  /**
   * A control flush to the LEFT edge, BEFORE the icon/title — a back chevron or
   * a close X (the settings takeover and the connector nav-stack dock their
   * close/back here). Pass a full-bleed `HeaderButton`; it supplies the bar's
   * left border, so the bar drops its left padding when present.
   */
  leading?: React.ReactNode;
  /**
   * Leading glyph to the left of the title — the platform 16px chrome size
   * (e.g. `<Icon slug="ticket" size={16} />` or a brand glyph like
   * `<AssistantIcon size={16} />`). The bar frames it muted + `shrink-0`
   * and clamps any child `<svg>` to 16px, so callers pass just the icon.
   */
  icon?: React.ReactNode;
  /** Title content (a string, or a node such as a name + badge). */
  title: React.ReactNode;
  /**
   * Trailing content, flush to the right edge. Pass full-bleed `HeaderButton`s
   * (X / + / gear) — they supply the bar's right border, so the bar drops its
   * right padding. For an INSET trailing control (e.g. an inline outline
   * `Button`) set `insetActions` to keep the symmetric `pr-4`.
   */
  actions?: React.ReactNode;
  /** Keep `pr-4` even with `actions` present (non-flush / inset trailing controls). */
  insetActions?: boolean;
  /** Extra classes on the `<header>`. */
  className?: string;
}

/**
 * The platform's canonical **panel title bar**: the `h-12` bordered header that
 * tops every docked side panel and rail — Assistant, View config, Details,
 * All Sources, the contacts profile panels, … One bar in one place: a leading
 * 16px icon, a medium primary title, and a flush trailing actions slot.
 * `SidePanel` composes this, and the standalone rail panels render it directly,
 * so a title-bar change (like adding the leading icon slot) lands everywhere at
 * once instead of being re-pasted per copy.
 */
export function PanelHeader({
  leading,
  icon,
  title,
  actions,
  insetActions = false,
  className,
}: PanelHeaderProps) {
  // A flush, full-bleed HeaderButton supplies the adjacent border itself, so the
  // bar drops that side's padding: `leading` → no `pl-4`, a flush trailing action
  // → no `pr-4` (inset/no actions keep it symmetric).
  const flushLeft = leading != null;
  const flushRight = actions != null && !insetActions;
  return (
    <header
      className={cn(
        "flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border-default",
        !flushLeft && "pl-4",
        !flushRight && "pr-4",
        className,
      )}
    >
      <span className="flex min-w-0 items-center gap-2">
        {leading != null && (
          <span className="flex shrink-0 items-center">{leading}</span>
        )}
        {icon != null && (
          <span className="flex shrink-0 items-center text-text-secondary [&_svg]:size-4">
            {icon}
          </span>
        )}
        <Label
          as="span"
          className="min-w-0 truncate text-body-sm font-medium text-text-primary"
        >
          {title}
        </Label>
      </span>
      {actions != null && (
        <span className="flex shrink-0 items-center">{actions}</span>
      )}
    </header>
  );
}
