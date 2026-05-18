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

import type { DragEvent, KeyboardEvent } from "react";

import { cn } from "@/lib/utils";

/**
 * Custom MIME type for our drag payload. Picked to avoid colliding with
 * any browser-native type — "application/json" would be ambiguous, and
 * "text/plain" would be picked up by random drop zones (browser address
 * bar included).
 */
export const TOKEN_DRAG_MIME = "application/x-design-system-token";

export interface TokenDragPayload {
  tokenId: string;
  family: string;
  name: string;
}

/**
 * Parse the `dataTransfer` payload set by a <TokenChip> drag source.
 * Returns `null` for anything malformed — drop handlers should treat
 * `null` as "not our payload, ignore the drop".
 */
export function parseTokenDragPayload(
  dt: DataTransfer | null,
): TokenDragPayload | null {
  if (!dt) return null;
  const raw = dt.getData(TOKEN_DRAG_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<TokenDragPayload>;
    if (
      typeof parsed?.tokenId === "string" &&
      typeof parsed?.family === "string" &&
      typeof parsed?.name === "string"
    ) {
      return { tokenId: parsed.tokenId, family: parsed.family, name: parsed.name };
    }
  } catch {
    /* swallow */
  }
  return null;
}

/**
 * Cheap predicate for drop handlers: "is a TokenChip currently being
 * dragged?". Avoids parsing the payload (browsers only expose
 * `getData()` on `drop` for security reasons, but `types` is readable
 * during `dragover`/`dragenter`).
 */
export function dragHasTokenPayload(dt: DataTransfer | null): boolean {
  if (!dt) return false;
  // `DataTransferItemList` doesn't implement `.includes()` in every
  // browser/JSDOM; iterate defensively.
  for (let i = 0; i < dt.types.length; i++) {
    if (dt.types[i] === TOKEN_DRAG_MIME) return true;
  }
  return false;
}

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
  color: "border-pink-300/60 bg-pink-50 text-pink-900 dark:bg-pink-950/40 dark:text-pink-100 dark:border-pink-700/40",
  typography:
    "border-indigo-300/60 bg-indigo-50 text-indigo-900 dark:bg-indigo-950/40 dark:text-indigo-100 dark:border-indigo-700/40",
  spacing:
    "border-emerald-300/60 bg-emerald-50 text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-100 dark:border-emerald-700/40",
  radius:
    "border-amber-300/60 bg-amber-50 text-amber-900 dark:bg-amber-950/40 dark:text-amber-100 dark:border-amber-700/40",
  shadow:
    "border-slate-300/60 bg-slate-50 text-slate-900 dark:bg-slate-950/40 dark:text-slate-100 dark:border-slate-700/40",
  motion:
    "border-violet-300/60 bg-violet-50 text-violet-900 dark:bg-violet-950/40 dark:text-violet-100 dark:border-violet-700/40",
  opacity:
    "border-zinc-300/60 bg-zinc-50 text-zinc-900 dark:bg-zinc-950/40 dark:text-zinc-100 dark:border-zinc-700/40",
  z_index:
    "border-cyan-300/60 bg-cyan-50 text-cyan-900 dark:bg-cyan-950/40 dark:text-cyan-100 dark:border-cyan-700/40",
  breakpoint:
    "border-orange-300/60 bg-orange-50 text-orange-900 dark:bg-orange-950/40 dark:text-orange-100 dark:border-orange-700/40",
  icon: "border-teal-300/60 bg-teal-50 text-teal-900 dark:bg-teal-950/40 dark:text-teal-100 dark:border-teal-700/40",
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
    ev.dataTransfer.setData(TOKEN_DRAG_MIME, JSON.stringify(payload));
    // ``move`` makes the cursor render as an arrow with a "+" hint, which
    // matches the bind/swap semantics on the props panel side.
    ev.dataTransfer.effectAllowed = "copyMove";
  };

  const handleKeyDown = (ev: KeyboardEvent<HTMLSpanElement>) => {
    if (!clickable) return;
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      onClick?.();
    }
  };

  return (
    <span
      role={clickable ? "button" : undefined}
      tabIndex={clickable ? 0 : undefined}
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
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10.5px] leading-4",
        "transition-colors select-none",
        clickable &&
          "cursor-pointer hover:ring-1 hover:ring-ring focus:outline-none focus:ring-2 focus:ring-ring",
        draggable && "cursor-grab active:cursor-grabbing",
        compact && "px-1.5 py-0 text-[10px]",
        FAMILY_TONE[family] ?? DEFAULT_TONE,
        className,
      )}
    >
      {swatchValue ? (
        <span
          aria-hidden
          className="inline-block h-2.5 w-2.5 shrink-0 rounded-full border border-black/10 dark:border-white/10"
          style={{ background: swatchValue }}
        />
      ) : (
        <span
          aria-hidden
          className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-current opacity-60"
        />
      )}
      <span className="text-muted-foreground/80">{family}</span>
      <span className="text-foreground/70">·</span>
      <span className="truncate">{name}</span>
    </span>
  );
}
