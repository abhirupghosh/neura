"use client"

import * as React from "react"
import { Input as InputPrimitive } from "@ui-sdk/react/input"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const inputVariants = cva(
  "w-full min-w-0 border border-border-default bg-bg-field-area px-3 text-text-primary transition-colors outline-none file:inline-flex file:h-6 file:border-0 file:bg-transparent file:text-body-sm file:font-medium file:text-text-primary placeholder:text-text-tertiary focus-visible:ring-1 focus-visible:ring-button-border-focus disabled:pointer-events-none disabled:cursor-not-allowed disabled:bg-bg-surface-pressed disabled:text-text-disabled disabled:opacity-50 aria-invalid:border-tone-danger-text aria-invalid:ring-1 aria-invalid:ring-tone-danger-text/40",
  {
    variants: {
      variant: {
        default: "",
        unstyled:
          "border-0 bg-transparent shadow-none focus-visible:ring-0 disabled:bg-transparent aria-invalid:border-0 aria-invalid:ring-0",
      },
      size: {
        // 16px on phones (iOS Safari zooms a focused input under 16px), 14px at
        // desktop density (≥768px) — the textarea.tsx pattern. The default size
        // backs EmailInput/PasswordInput, the auth screens' phone-reachable
        // fields (CLAUDE.md Rule 6 narrow auth exception). The dense sm/xs sizes
        // are desktop-only chrome, so they hold 14px.
        default: "h-9 text-body md:text-body-sm",
        sm: "h-8 text-body-sm",
        xs: "h-7 text-body-sm",
        /* Search row beside an icon. The base px-3 would pad the text twice. */
        flush: "h-10 px-0 text-body md:text-body-sm",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

function Input({
  className,
  type,
  variant,
  size,
  ...props
}: Omit<React.ComponentProps<"input">, "size"> &
  VariantProps<typeof inputVariants>) {
  return (
    <InputPrimitive
      type={type}
      data-slot="input"
      className={cn(inputVariants({ variant, size, className }))}
      {...(props as React.ComponentProps<typeof InputPrimitive>)}
    />
  )
}

export { Input }
