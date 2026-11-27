"use client"

import * as React from "react"
import {
  Checkbox as CheckboxPrimitive,
  CheckboxIndicator as CheckboxIndicatorPrimitive,
} from "@ui-sdk/react/checkbox"

import { cn } from "@/lib/utils"
import { CheckIcon } from "lucide-react"

type CheckboxProps = Omit<
  React.ComponentProps<typeof CheckboxPrimitive>,
  "checked"
> & {
  checked?: boolean | "indeterminate"
  indeterminate?: boolean
  /** Darker, thicker box when the default hairline disappears on a white card. */
  emphasis?: boolean
}

function Checkbox({
  className,
  checked,
  indeterminate,
  emphasis = false,
  ...props
}: CheckboxProps) {
  const isIndeterminate = indeterminate || checked === "indeterminate"
  const isChecked = checked === "indeterminate" ? false : checked

  return (
    <CheckboxPrimitive
      data-slot="checkbox"
      checked={isIndeterminate ? "indeterminate" : isChecked}
      className={cn(
        // Square-edged (rounded-none) to speak the flat-square container
        // language of the platform (design-lead round-2 C2). Was rounded-[4px].
        "peer relative flex size-4.5 shrink-0 items-center justify-center rounded-none border border-border-default transition-colors outline-none group-has-disabled/field:opacity-50 after:absolute after:-inset-x-3 after:-inset-y-2 focus-visible:ring-1 focus-visible:ring-button-border-focus disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-1 aria-invalid:ring-destructive/20 aria-invalid:aria-checked:border-primary dark:bg-input/30 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40 data-checked:border-button-cta-bg data-checked:bg-button-cta-bg data-checked:text-button-cta-fg data-indeterminate:border-button-cta-bg data-indeterminate:bg-button-cta-bg data-indeterminate:text-button-cta-fg",
        emphasis && "border-2 border-foreground/70",
        className
      )}
      {...props}
    >
      <CheckboxIndicatorPrimitive
        data-slot="checkbox-indicator"
        className="grid place-content-center text-current transition-none [&>svg]:size-4"
      >
        <CheckIcon />
      </CheckboxIndicatorPrimitive>
    </CheckboxPrimitive>
  )
}

export { Checkbox }
