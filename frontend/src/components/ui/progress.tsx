"use client"

import * as React from "react"

import { Progress as ProgressPrimitive } from "@base-ui/react/progress"

import { cn } from "@/lib/utils"

export type ProgressVariant = "default" | "subtle"
export type ProgressTextFormat =
  | "value"
  | "percent"
  | "fraction"
  | "mm:ss"
  | ((value: number | null, max: number) => React.ReactNode)

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n)
}

function formatProgressText(
  format: ProgressTextFormat,
  value: number | null,
  max: number,
): React.ReactNode {
  if (typeof format === "function") return format(value, max)
  if (value == null) return ""
  switch (format) {
    case "percent": {
      const pct = max > 0 ? Math.round((value / max) * 100) : 0
      return `${pct}%`
    }
    case "fraction":
      return `${value} / ${max}`
    case "mm:ss": {
      const total = Math.max(0, Math.floor(value))
      return `${pad2(Math.floor(total / 60))}:${pad2(total % 60)}`
    }
    case "value":
    default:
      return String(value)
  }
}

type ProgressProps = Omit<ProgressPrimitive.Root.Props, "value"> & {
  /** Determinate value; omit (or use `indeterminate`) when the total is unknown. */
  value?: number | null
  variant?: ProgressVariant
  /** When true, renders a trailing label derived from `value` + `max`. */
  showLabel?: boolean
  /** Label formatter. Defaults to "percent" when `showLabel` is on. */
  labelFormat?: ProgressTextFormat
  /**
   * Indeterminate treatment for work with no known total (e.g. a windowed
   * backfill sweep). base-ui paints no indicator width for a `null` value, so
   * the indicator gets a pulsing third-width bar (disabled under reduced
   * motion). `value` is ignored and any trailing label is suppressed.
   */
  indeterminate?: boolean
}

function Progress({
  className,
  children,
  value,
  max = 100,
  variant = "default",
  showLabel,
  labelFormat = "percent",
  indeterminate,
  ...props
}: ProgressProps) {
  return (
    <ProgressPrimitive.Root
      value={indeterminate ? null : (value ?? null)}
      max={max}
      data-slot="progress"
      data-variant={variant}
      className={cn("group/progress flex items-center gap-3", className)}
      {...props}
    >
      {children}
      <ProgressTrack>
        <ProgressIndicator
          className={
            indeterminate
              ? "w-1/3 animate-pulse motion-reduce:animate-none"
              : undefined
          }
        />
      </ProgressTrack>
      {showLabel && !indeterminate ? (
        <span
          data-slot="progress-label"
          className="font-mono text-caption tabular-nums text-text-tertiary"
        >
          {formatProgressText(labelFormat, value ?? null, max)}
        </span>
      ) : null}
    </ProgressPrimitive.Root>
  )
}

function ProgressTrack({ className, ...props }: ProgressPrimitive.Track.Props) {
  return (
    <ProgressPrimitive.Track
      className={cn(
        "relative flex h-1 flex-1 items-center overflow-x-hidden rounded-full bg-muted",
        className
      )}
      data-slot="progress-track"
      {...props}
    />
  )
}

function ProgressIndicator({
  className,
  ...props
}: ProgressPrimitive.Indicator.Props) {
  return (
    <ProgressPrimitive.Indicator
      data-slot="progress-indicator"
      className={cn(
        "h-full bg-primary transition-all group-data-[variant=subtle]/progress:bg-text-tertiary",
        className
      )}
      {...props}
    />
  )
}

export {
  Progress,
  ProgressTrack,
  ProgressIndicator,
}
