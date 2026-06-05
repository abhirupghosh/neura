/**
 * <TokenChip /> — atomic, draggable pill for a design-system token.
 *
 * Shared visual primitive used by:
 *   - {@link TokensTab} bindings list
 *   - {@link TokensTab} token palette (drag source)
 *   - {@link PropsPanel} drop targets (rendered inside the prop row when
 *     a binding exists)
 *   - TODO(NEURA-544): the JSON token rows in
 *     `<CodeResourceTab language="tokens">` will import this same chip
 *     so click-to-navigate works in code views without duplicating the
 *     visual treatment.
 *
 * Public API:
 *   <TokenChip
 *     family="color"
 *     name="primary-500"
 *     tokenId={uuid}         // required when draggable
 *     onClick={() => navigate(...)}
 *     draggable                // opt-in; default false
 *     swatchValue?           // when present, a tiny inline preview block
 *   />
 *
 * Drag payload (matches the parser in {@link parseTokenDragPayload}):
 *
 *   dataTransfer.types includes "application/x-design-system-token"
 *   dataTransfer.getData("application/x-design-system-token") =
 *     JSON.stringify({ tokenId, family, name })
 *
 * We deliberately stay on HTML5 drag-and-drop here (no `react-dnd`
 * dependency). The surface is small — one source, a handful of targets —
 * and HTML5 DnD plays nicely with Next.js SSR (the listeners attach on
 * mount, never during render).
 */
"use client";

import type { DragEvent, KeyboardEvent, ReactNode } from "react";

import { cn } from "@/lib/utils";
import { DESIGN_SYSTEM_DND_TYPE, type TokenDragPayload } from "./token-chip-dnd";

export interface TokenChipProps {
  /** Token family (e.g. ``color``). Drives icon/colour. */
  family: string;
  /** Token name (e.g. ``primary-500``). */
  name: string;
  /**
   * Backend token UUID. REQUIRED when ``draggable`` so the drop
   * handler can call the bind endpoint without a second lookup.
   * Optional when the chip is purely visual (e.g. a placeholder).
   */
  tokenId?: string | null;
  /** Click handler — fired on chip click AND on Enter/Space when focused. */
  onClick?: () => void;
  /** Enable HTML5 drag. When true ``tokenId`` must be provided. */
  draggable?: boolean;
  /**
   * Optional inline preview block (a tiny colour swatch, glyph, etc).
   * For color tokens, callers pass the resolved CSS value here so the
   * chip carries a swatch.
   */
  swatchValue?: string | null;
  /** When true, render in a "compact" half-height variant. */
  compact?: boolean;
  /** Optional aria-label override; defaults to ``"<family> · <name>"``. */
  ariaLabel?: string;
  /** Extra classes. */
  className?: string;
  /** Test id override (default ``token-chip-<family>-<name>``). */
  "data-testid"?: string;
}

const FAMILY_TONE: Record<string, string> = {
  color: "border-border bg-accent text-accent-foreground",
  typography: "border-border bg-surface-info text-surface-info-foreground",
  spacing: "border-surface-success-border bg-surface-success text-surface-success-foreground",
  radius: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  shadow: "border-border bg-muted text-muted-foreground",
  motion: "border-border bg-accent text-accent-foreground",
  opacity: "border-border bg-muted text-muted-foreground",
  z_index: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  breakpoint: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  icon: "border-border bg-surface-info text-surface-info-foreground",
};

const DEFAULT_TONE =
  "border-border bg-muted/30 text-foreground";

export function TokenChip({
  family,
  name,
  tokenId,
  onClick,
  draggable = false,
  swatchValue,
  compact,
  ariaLabel,
  className,
  ...rest
}: TokenChipProps) {
  const testId = rest["data-testid"] ?? `token-chip-${family}-${name}`;
  const label = ariaLabel ?? `${family} · ${name}`;
  const clickable = Boolean(onClick);

  const handleDragStart = (ev: DragEvent<HTMLSpanElement>) => {
    if (!draggable || !tokenId) {
      // Without a tokenId the drop handler has nothing to bind. Cancel
      // the drag so accidental drops don't fire half-formed payloads.
      ev.preventDefault();
      return;
    }
    const payload: TokenDragPayload = { tokenId, family, name };
    ev.dataTransfer.setData(DESIGN_SYSTEM_DND_TYPE, JSON.stringify(payload));
    // ``move`` makes the cursor render as an arrow with a "+" hint, which
    // matches the bind/swap semantics on the props panel side.
    ev.dataTransfer.effectAllowed = "copyMove";
  };

  const handleKeyDown = (ev: KeyboardEvent<HTMLElement>) => {
    if (!clickable) return;
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      onClick?.();
    }
  };

  const chipClassName = cn(
    "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10.5px] leading-4",
    "transition-colors select-none",
    clickable &&
      "cursor-pointer hover:ring-1 hover:ring-ring focus:outline-none focus:ring-2 focus:ring-ring",
    draggable && "cursor-grab active:cursor-grabbing",
    compact && "px-1.5 py-0 text-[10px]",
    FAMILY_TONE[family] ?? DEFAULT_TONE,
    className,
  );

  const chipContent: ReactNode = (
    <>
      {swatchValue ? (
        <span
          aria-hidden
          className="inline-block size-2.5 shrink-0 rounded-full border border-black/10 dark:border-white/10"
          style={{ background: swatchValue }}
        />
      ) : (
        <span
          aria-hidden
          className="inline-block size-1.5 shrink-0 rounded-full bg-current opacity-60"
        />
      )}
      <span className="text-muted-foreground/80">{family}</span>
      <span className="text-foreground/70">·</span>
      <span className="truncate">{name}</span>
    </>
  );

  if (clickable) {
    return (
      <button
        type="button"
        aria-label={label}
        title={label}
        onClick={onClick}
        onKeyDown={handleKeyDown}
        draggable={draggable && Boolean(tokenId)}
        onDragStart={draggable ? handleDragStart : undefined}
        data-testid={testId}
        data-token-id={tokenId ?? undefined}
        data-token-family={family}
        data-token-name={name}
        data-draggable={draggable ? "true" : undefined}
        className={chipClassName}
      >
        {chipContent}
      </button>
    );
  }

  return (
    <span
      aria-label={label}
      title={label}
      draggable={draggable && Boolean(tokenId)}
      onDragStart={draggable ? handleDragStart : undefined}
      data-testid={testId}
      data-token-id={tokenId ?? undefined}
      data-token-family={family}
      data-token-name={name}
      data-draggable={draggable ? "true" : undefined}
      className={chipClassName}
    >
      {chipContent}
    </span>
  );
}
