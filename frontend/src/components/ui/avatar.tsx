"use client"

import * as React from "react"
import { Avatar as AvatarPrimitive } from "@base-ui/react/avatar"

import { cn } from "@/lib/utils"

export type AvatarSize = "default" | "sm" | "lg"
export type AvatarShape = "circle" | "square"

const SHAPE_CLASSES: Record<AvatarShape, string> = {
  circle: "rounded-full after:rounded-full",
  square: "rounded-md after:rounded-md",
}

type AvatarRootProps = AvatarPrimitive.Root.Props & {
  size?: AvatarSize
  shape?: AvatarShape
  /**
   * Convenience: when set as a plain string, the wrapper auto-composes
   * `AvatarImage` (if `src` provided) + an `AvatarFallback` rendering the
   * string. Lets the codegen path emit `<Avatar fallback="AP" />` without
   * wiring children manually. When `children` are provided, fallback is
   * ignored in favour of the explicit composition.
   */
  fallback?: React.ReactNode
  /**
   * Optional image URL. Paired with `fallback` so the wrapper renders the
   * full image+fallback subtree on its own. Ignored when `children` are
   * provided.
   */
  src?: string
  /** Alt text for the optional `src` image. Defaults to fallback string. */
  alt?: string
  /**
   * Defensive prop sink: codegen may emit an `iconSlug` on any atom from a
   * `props_override`. Avatar doesn't use it but we destructure to keep it
   * out of the spread → DOM `<span>` (else React 19 emits a "does not
   * recognize the `iconSlug` prop" warning).
   */
  iconSlug?: string | null
}

function Avatar({
  className,
  size = "default",
  shape = "circle",
  fallback,
  src,
  alt,
  iconSlug: _iconSlug,
  children,
  ...props
}: AvatarRootProps) {
  const autoCompose = children == null && (fallback != null || src != null)
  const fallbackString = typeof fallback === "string" ? fallback : undefined
  const resolvedAlt = alt ?? fallbackString ?? "Avatar"
  return (
    <AvatarPrimitive.Root
      data-slot="avatar"
      data-size={size}
      data-shape={shape}
      className={cn(
        "group/avatar relative flex size-8 shrink-0 select-none after:absolute after:inset-0 after:border after:border-border after:mix-blend-darken data-[size=lg]:size-10 data-[size=sm]:size-6 dark:after:mix-blend-lighten",
        SHAPE_CLASSES[shape],
        className
      )}
      {...props}
    >
      {autoCompose ? (
        <>
          {src && <AvatarImage src={src} alt={resolvedAlt} />}
          {fallback != null && <AvatarFallback>{fallback}</AvatarFallback>}
        </>
      ) : (
        children
      )}
    </AvatarPrimitive.Root>
  )
}

function AvatarImage({ className, ...props }: AvatarPrimitive.Image.Props) {
  return (
    <AvatarPrimitive.Image
      data-slot="avatar-image"
      className={cn(
        "aspect-square size-full rounded-full object-cover group-data-[shape=square]/avatar:rounded-md",
        className
      )}
      {...props}
    />
  )
}

function AvatarFallback({
  className,
  ...props
}: AvatarPrimitive.Fallback.Props) {
  return (
    <AvatarPrimitive.Fallback
      data-slot="avatar-fallback"
      className={cn(
        "inline-flex size-full items-center justify-center rounded-full bg-bg-surface-pressed text-caption font-medium text-foreground group-data-[size=lg]/avatar:text-body-sm group-data-[shape=square]/avatar:rounded-md",
        className
      )}
      {...props}
    />
  )
}

function AvatarBadge({ className, ...props }: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="avatar-badge"
      className={cn(
        "absolute right-0 bottom-0 z-10 inline-flex items-center justify-center rounded-full bg-primary text-primary-foreground bg-blend-color ring-2 ring-background select-none",
        "group-data-[size=sm]/avatar:size-2 group-data-[size=sm]/avatar:[&>svg]:hidden",
        "group-data-[size=default]/avatar:size-2.5 group-data-[size=default]/avatar:[&>svg]:size-2",
        "group-data-[size=lg]/avatar:size-3 group-data-[size=lg]/avatar:[&>svg]:size-2",
        className
      )}
      {...props}
    />
  )
}

function AvatarGroup({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="avatar-group"
      className={cn(
        "group/avatar-group flex -space-x-2 *:data-[slot=avatar]:ring-2 *:data-[slot=avatar]:ring-background",
        className
      )}
      {...props}
    />
  )
}

function AvatarGroupCount({
  className,
  ...props
}: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="avatar-group-count"
      className={cn(
        "relative flex size-8 shrink-0 items-center justify-center rounded-full bg-bg-surface-pressed text-body-sm text-muted-foreground ring-2 ring-background group-has-data-[size=lg]/avatar-group:size-10 group-has-data-[size=sm]/avatar-group:size-6 [&>svg]:size-4 group-has-data-[size=lg]/avatar-group:[&>svg]:size-5 group-has-data-[size=sm]/avatar-group:[&>svg]:size-3",
        className
      )}
      {...props}
    />
  )
}

export {
  Avatar,
  AvatarImage,
  AvatarFallback,
  AvatarGroup,
  AvatarGroupCount,
  AvatarBadge,
}
