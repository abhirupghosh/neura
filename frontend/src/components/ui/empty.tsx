"use client"

import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"
import { Icon } from "@/components/ui/icon-registry"

const emptyRootVariants = cva(
  "flex w-full min-w-0 flex-1 flex-col items-center justify-center gap-2 text-center text-balance transition-colors",
  {
    variants: {
      variant: {
        default:
          "rounded-xl border border-dashed border-border-default p-6 text-text-tertiary",
        dashed:
          "border border-dashed border-border-default p-3 text-text-tertiary cursor-pointer hover:bg-bg-surface-hover hover:text-text-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-button-border-focus",
        plain: "p-2 text-text-tertiary",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

export type EmptyVariant = NonNullable<
  VariantProps<typeof emptyRootVariants>["variant"]
>

export type EmptyProps = Omit<React.ComponentProps<"div">, "children"> &
  VariantProps<typeof emptyRootVariants> & {
    /**
     * Single-line label rendered inline with the icon. When omitted, callers
     * can still nest <EmptyHeader> / <EmptyTitle> / <EmptyDescription> as
     * children (legacy compositional path).
     */
    label?: React.ReactNode
    /** Optional kebab-case icon slug. Rendered at 16px before the label. */
    iconSlug?: string | null
    /** Children take precedence when provided (compositional override). */
    children?: React.ReactNode
  }

/**
 * Empty-state placeholder. Two usage modes:
 *
 * 1. Inline (`<Empty label="+ Click to add" iconSlug="plus" />`) — single
 *    row composed of an optional icon + label. Used for kanban "add card"
 *    slots, blank table rows, etc.
 * 2. Compositional (`<Empty><EmptyHeader>…</EmptyHeader>…</Empty>`) —
 *    nested header/title/description for the larger "nothing here yet"
 *    full-bleed empty states. Legacy callers keep working.
 */
function Empty({
  className,
  variant,
  label,
  iconSlug,
  children,
  ...props
}: EmptyProps) {
  const renderInline = children == null && (label != null || iconSlug != null)
  return (
    <div
      data-slot="empty"
      data-variant={variant ?? "default"}
      className={cn(emptyRootVariants({ variant }), className)}
      {...props}
    >
      {renderInline ? (
        <span className="inline-flex items-center justify-center gap-1.5 text-body-sm text-current">
          {iconSlug != null && (
            <Icon slug={iconSlug} size={16} aria-hidden className="text-current" />
          )}
          {label != null && <span>{label}</span>}
        </span>
      ) : (
        children
      )}
    </div>
  )
}

function EmptyHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="empty-header"
      className={cn("flex max-w-sm flex-col items-center gap-2", className)}
      {...props}
    />
  )
}

const emptyMediaVariants = cva(
  "mb-2 flex shrink-0 items-center justify-center [&_svg]:pointer-events-none [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "bg-transparent",
        icon: "flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted text-foreground [&_svg:not([class*='size-'])]:size-4",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

function EmptyMedia({
  className,
  variant = "default",
  ...props
}: React.ComponentProps<"div"> & VariantProps<typeof emptyMediaVariants>) {
  return (
    <div
      data-slot="empty-icon"
      data-variant={variant}
      className={cn(emptyMediaVariants({ variant, className }))}
      {...props}
    />
  )
}

function EmptyTitle({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="empty-title"
      className={cn(
        "font-heading text-body-sm font-medium tracking-tight",
        className
      )}
      {...props}
    />
  )
}

function EmptyDescription({ className, ...props }: React.ComponentProps<"p">) {
  return (
    <div
      data-slot="empty-description"
      className={cn(
        "text-body-sm/relaxed text-muted-foreground [&>a]:underline [&>a]:underline-offset-4 [&>a:hover]:text-primary",
        className
      )}
      {...props}
    />
  )
}

function EmptyContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="empty-content"
      className={cn(
        "flex w-full max-w-sm min-w-0 flex-col items-center gap-2.5 text-body-sm text-balance",
        className
      )}
      {...props}
    />
  )
}

export {
  Empty,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
  EmptyContent,
  EmptyMedia,
}
