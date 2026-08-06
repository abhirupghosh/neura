"use client"

import { Checkbox as CheckboxPrimitive } from "@base-ui/react/checkbox"

import { cn } from "@/lib/utils"
import { CheckIcon } from "lucide-react"

type CheckboxProps = Omit<CheckboxPrimitive.Root.Props, "checked" | "indeterminate"> & {
  /**
   * Radix-compat: accepts `true | false | "indeterminate"`. Mapped to Base UI's
   * `checked` + `indeterminate` props.
   */
  checked?: boolean | "indeterminate"
  indeterminate?: boolean
}

function Checkbox({
  className,
  checked,
  indeterminate,
  ...props
}: CheckboxProps) {
  const isIndeterminate = indeterminate || checked === "indeterminate"
  const isChecked = checked === "indeterminate" ? false : checked

  return (
    <CheckboxPrimitive.Root
      data-slot="checkbox"
      checked={isChecked}
      indeterminate={isIndeterminate}
      className={cn(
        // Square-edged (rounded-none) to speak the flat-square container
        // language of the platform (design-lead round-2 C2). Was rounded-[4px].
        "peer relative flex size-4.5 shrink-0 items-center justify-center rounded-none border border-border-default transition-colors outline-none group-has-disabled/field:opacity-50 after:absolute after:-inset-x-3 after:-inset-y-2 focus-visible:ring-1 focus-visible:ring-button-border-focus disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-1 aria-invalid:ring-destructive/20 aria-invalid:aria-checked:border-primary dark:bg-input/30 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40 data-checked:border-button-cta-bg data-checked:bg-button-cta-bg data-checked:text-button-cta-fg data-indeterminate:border-button-cta-bg data-indeterminate:bg-button-cta-bg data-indeterminate:text-button-cta-fg",
        className
      )}
      {...props}
    >
      <CheckboxPrimitive.Indicator
        data-slot="checkbox-indicator"
        className="grid place-content-center text-current transition-none [&>svg]:size-4"
      >
        <CheckIcon />
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  )
}

export { Checkbox }
