"use client"

import * as React from "react"
import { Textarea as TextareaPrimitive } from "@ui-sdk/react/textarea"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const textareaVariants = cva(
  "flex field-sizing-content min-h-16 w-full border border-border-default bg-bg-field-area px-2.5 py-2 text-body transition-colors outline-none placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-button-border-focus disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-1 aria-invalid:ring-destructive/20 md:text-body-sm dark:disabled:bg-input/80 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40",
  {
    variants: {
      variant: {
        default: "",
        unstyled:
          "rounded-none border-0 bg-transparent shadow-none focus-visible:border-0 focus-visible:ring-0 disabled:bg-transparent aria-invalid:border-0 aria-invalid:ring-0 dark:bg-transparent dark:disabled:bg-transparent",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

function Textarea({
  className,
  variant,
  ...props
}: React.ComponentProps<"textarea"> & VariantProps<typeof textareaVariants>) {
  return (
    <TextareaPrimitive
      data-slot="textarea"
      className={cn(textareaVariants({ variant, className }))}
      autoResize={false}
      {...(props as React.ComponentProps<typeof TextareaPrimitive>)}
    />
  )
}

export { Textarea }
