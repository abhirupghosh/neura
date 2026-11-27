"use client"

import * as React from "react"
import { Search } from "lucide-react"

import { cn } from "@/lib/utils"
import { Input } from "@/components/ui/input"

export interface SearchFieldProps
  extends Omit<
    React.ComponentProps<typeof Input>,
    "value" | "onChange" | "className" | "variant"
  > {
  value: string
  onValueChange: (value: string) => void
  /** Applied to the outer bordered box (size it here, e.g. `w-56`, `flex-1`). */
  className?: string
  /** `contrast` darkens the outline so the field separates from a gray page. */
  variant?: "default" | "contrast"
}

/**
 * The canonical search box: a 32px bordered field with a leading magnifier and
 * a borderless inner input, focus ring on the box. One component for every
 * search affordance (the views `ViewBar`, the data-sources `FilesHeaderBar`,
 * the ticket queue rail) so search reads identically across the platform.
 */
export const SearchField = React.forwardRef<HTMLInputElement, SearchFieldProps>(
  function SearchField(
    {
      value,
      onValueChange,
      className,
      placeholder = "Search…",
      variant = "default",
      ...props
    },
    ref,
  ) {
    return (
      <div
        data-slot="search-field"
        className={cn(
          "flex h-8 items-center gap-2 rounded-md border border-border-default bg-bg-surface px-2.5 text-body-sm text-text-secondary focus-within:border-border-focus",
          variant === "contrast" && "border-foreground/70",
          className,
        )}
      >
        <Search size={14} className="shrink-0 text-text-tertiary" aria-hidden />
        <Input
          variant="unstyled"
          value={value}
          onChange={(e) => onValueChange(e.target.value)}
          placeholder={placeholder}
          className="h-full min-w-0 flex-1 p-0 text-body-sm"
          {...props}
          ref={ref}
        />
      </div>
    )
  },
)
SearchField.displayName = "SearchField"
