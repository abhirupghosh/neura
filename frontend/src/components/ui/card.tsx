import * as React from "react"

import { cn } from "@/lib/utils"

export type CardSize = "default" | "sm"
export type CardPadding = "none" | "sm" | "md" | "lg"
export type CardVariant =
  | "default"
  | "ghost"
  | "info"
  | "success"
  | "warning"
  | "danger"
export type CardElevation = "flat" | "raised"

const CARD_PADDING_PY: Record<CardPadding, string> = {
  none: "py-0",
  sm: "py-3",
  md: "py-4",
  lg: "py-6",
}

const CARD_VARIANT_TONE: Record<CardVariant, string> = {
  default: "bg-bg-surface border-border-default",
  // No fill — the card sits transparent so its surroundings show through;
  // keeps the default border. For cards that read flat at rest and only
  // gain a surface on interaction (e.g. board/kanban tiles that fill on hover).
  ghost: "bg-transparent border-border-default",
  info: "bg-tone-info-bg border-tone-info-text/20",
  success: "bg-tone-success-bg border-tone-success-text/20",
  warning: "bg-tone-warning-bg border-tone-warning-text/20",
  danger: "bg-tone-danger-bg border-tone-danger-text/20",
}

// Chrome elevation — the platform Card is square + flat by default; `raised`
// is the opt-in chat-card recipe (rounded corners + a soft shadow). Keep it
// chat-scoped; platform cards stay flat.
const CARD_ELEVATION: Record<CardElevation, string> = {
  flat: "",
  raised: "rounded-xl shadow-sm",
}

type CardProps = React.ComponentProps<"div"> & {
  size?: CardSize
  /**
   * Outer vertical padding + inner-slot horizontal padding. Decoupled from
   * `size` so callers can keep the default gap and just tune breathing room.
   * Defaults to "sm" when size="sm", otherwise "md".
   */
  padding?: CardPadding
  /**
   * Tone treatment — switches the border + background colors. Tone text
   * colors stay on the existing text utilities so labels remain on-brand.
   */
  variant?: CardVariant
  /**
   * Chrome elevation. `flat` (default) keeps the platform's square + flat
   * card; `raised` opts into the chat-card recipe (rounded-xl + shadow-sm).
   */
  elevation?: CardElevation
  /**
   * Turns the card into a clickable surface — adds cursor/hover/transition +
   * the shared button focus ring, defaults role="button" + tabIndex={0}, and
   * translates Enter/Space into a click. Pair with an `onClick`.
   */
  interactive?: boolean
  /**
   * Selected (pressed) fill for an interactive card. Only meaningful with
   * `interactive`; the caller owns any ARIA (e.g. aria-current/aria-pressed).
   */
  selected?: boolean
  title?: React.ReactNode
  description?: React.ReactNode
  valueText?: React.ReactNode
  footerText?: React.ReactNode
  /**
   * Structured-content footer slot. Rendered inside CardFooter when the
   * `title` / `description` / `valueText` props are used to drive layout
   * (i.e. children are not provided).
   */
  footer?: React.ReactNode
}

function Card({
  className,
  size = "default",
  padding,
  variant = "default",
  elevation = "flat",
  interactive = false,
  selected = false,
  role,
  tabIndex,
  onKeyDown,
  title,
  description,
  valueText,
  footerText,
  footer,
  children,
  ...props
}: CardProps) {
  const propsView = props as Record<string, unknown>
  const dataValueText = propsView["data-value-text"] as React.ReactNode | undefined
  const dataFooterText = propsView["data-footer-text"] as React.ReactNode | undefined
  const resolvedValueText = valueText ?? dataValueText
  const resolvedFooterText = footerText ?? dataFooterText
  const resolvedPadding: CardPadding = padding ?? (size === "sm" ? "sm" : "md")
  const hasTextContent =
    children == null &&
    (title != null ||
      description != null ||
      resolvedValueText != null ||
      resolvedFooterText != null ||
      footer != null)
  // Interactive (clickable) card chrome. Variant-matched hover fill: ghost
  // rests transparent so it fills to bg-bg-surface; every other variant rests
  // on bg-bg-surface so it fills to bg-bg-surface-hover. Focus recipe copied
  // verbatim from button.tsx (the one shared ring).
  const interactiveHover =
    variant === "ghost" ? "hover:bg-bg-surface" : "hover:bg-bg-surface-hover"
  const interactiveClass = interactive
    ? cn(
        "cursor-pointer transition-colors duration-75 outline-none focus-visible:ring-1 focus-visible:ring-button-border-focus",
        selected ? "bg-bg-surface-pressed" : interactiveHover
      )
    : undefined
  // Atom-owned keyboard activation so call sites stop hand-wiring onKeyDown;
  // Enter/Space fire the consumer's onClick (still forwarded via ...props).
  const handleKeyDown = interactive
    ? (e: React.KeyboardEvent<HTMLDivElement>) => {
        onKeyDown?.(e)
        // Only activate on keys pressed on the card itself — a nested
        // interactive descendant (button/input) keeps its native behavior.
        if (e.target !== e.currentTarget) return
        if (!e.defaultPrevented && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault()
          e.currentTarget.click()
        }
      }
    : onKeyDown
  return (
    <div
      data-slot="card"
      data-size={size}
      data-padding={resolvedPadding}
      data-variant={variant}
      data-elevation={elevation}
      data-interactive={interactive ? "" : undefined}
      data-selected={interactive && selected ? "" : undefined}
      role={interactive ? (role ?? "button") : role}
      tabIndex={interactive ? (tabIndex ?? 0) : tabIndex}
      onKeyDown={handleKeyDown}
      title={typeof title === "string" ? title : undefined}
      className={cn(
        "group/card flex flex-col gap-4 overflow-hidden text-body-sm text-text-primary border has-data-[slot=card-footer]:pb-0 data-[size=sm]:gap-3 data-[size=sm]:has-data-[slot=card-footer]:pb-0",
        CARD_VARIANT_TONE[variant],
        CARD_PADDING_PY[resolvedPadding],
        CARD_ELEVATION[elevation],
        interactiveClass,
        className
      )}
      {...props}
    >
      {hasTextContent ? (
        <>
          {(title != null || description != null) && (
            <CardHeader>
              {title != null && <CardTitle>{title}</CardTitle>}
              {description != null && <CardDescription>{description}</CardDescription>}
            </CardHeader>
          )}
          {resolvedValueText != null && (
            <CardContent>
              <div className="text-h3 text-text-primary tabular-nums">{resolvedValueText}</div>
            </CardContent>
          )}
          {(resolvedFooterText != null || footer != null) && (
            <CardFooter>
              {footer != null ? (
                footer
              ) : (
                <div className="text-caption text-text-tertiary">{resolvedFooterText}</div>
              )}
            </CardFooter>
          )}
        </>
      ) : (
        children
      )}
    </div>
  )
}

function CardHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-header"
      className={cn(
        "group/card-header @container/card-header grid auto-rows-min items-start gap-1 px-4 group-data-[padding=none]/card:px-0 group-data-[padding=sm]/card:px-3 group-data-[padding=lg]/card:px-6 has-data-[slot=card-action]:grid-cols-[1fr_auto] has-data-[slot=card-description]:grid-rows-[auto_auto] [.border-b]:pb-4 group-data-[size=sm]/card:[.border-b]:pb-3",
        className
      )}
      {...props}
    />
  )
}

function CardTitle({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-title"
      className={cn(
        "font-heading text-h5 text-text-primary group-data-[size=sm]/card:text-body-sm",
        className
      )}
      {...props}
    />
  )
}

function CardDescription({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-description"
      className={cn("text-body-sm text-text-secondary", className)}
      {...props}
    />
  )
}

function CardAction({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-action"
      className={cn(
        "col-start-2 row-span-2 row-start-1 self-start justify-self-end",
        className
      )}
      {...props}
    />
  )
}

function CardContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-content"
      className={cn(
        "px-4 group-data-[padding=none]/card:px-0 group-data-[padding=sm]/card:px-3 group-data-[padding=lg]/card:px-6",
        className
      )}
      {...props}
    />
  )
}

function CardFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-footer"
      className={cn(
        "flex items-center border-t border-border-subtle bg-bg-surface-hover/50 p-4 group-data-[padding=none]/card:p-0 group-data-[padding=sm]/card:p-3 group-data-[padding=lg]/card:p-6",
        className
      )}
      {...props}
    />
  )
}

export {
  Card,
  CardHeader,
  CardFooter,
  CardTitle,
  CardAction,
  CardDescription,
  CardContent,
}
