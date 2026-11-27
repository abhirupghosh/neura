"use client";

import * as React from "react";
import { Button as ButtonPrimitive } from "@ui-sdk/react/button";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "group/button inline-flex shrink-0 items-center justify-center border border-transparent bg-clip-padding font-sans text-button-text whitespace-nowrap transition-colors outline-none select-none focus-visible:ring-1 focus-visible:ring-button-border-focus disabled:pointer-events-none disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-1 aria-invalid:ring-destructive/40 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default:
          "bg-button-cta-bg text-button-cta-fg hover:bg-button-cta-bg-hover active:bg-button-cta-bg-active",
        cta:
          "bg-button-cta-bg text-button-cta-fg hover:bg-button-cta-bg-hover active:bg-button-cta-bg-active",
        // Icon mark on the light coral fails 3:1 once the shared disabled fade runs.
        // The darker coral keeps a white glyph readable while the field is empty.
        send:
          "bg-primary-strong text-primary-foreground hover:bg-primary-strong/90 active:bg-primary-strong disabled:opacity-100",
        outline:
          "border-border-default bg-bg-surface text-text-primary hover:bg-button-ghost-bg-hover aria-expanded:bg-button-ghost-bg-hover",
        "outline-strong":
          "border-foreground/70 bg-bg-surface text-text-primary hover:bg-button-ghost-bg-hover aria-expanded:bg-button-ghost-bg-hover disabled:opacity-100",
        secondary:
          "bg-button-secondary-bg text-text-primary hover:bg-button-secondary-bg-hover active:bg-button-secondary-bg-active aria-expanded:bg-button-secondary-bg",
        ghost:
          "bg-transparent text-text-primary hover:bg-button-ghost-bg-hover active:bg-button-ghost-bg-active aria-expanded:bg-button-ghost-bg-hover",
        destructive:
          "bg-tone-danger-bg text-tone-danger-text hover:bg-tone-danger-bg/80 focus-visible:ring-tone-danger-text",
        link: "text-text-link underline-offset-4 hover:underline",
        // low-emphasis inline action (clear/dismiss), NOT navigation
        "link-muted":
          "text-text-tertiary underline underline-offset-2 hover:text-text-secondary",
        "ghost-danger":
          "bg-transparent text-text-danger hover:bg-button-ghost-bg-hover active:bg-button-ghost-bg-active aria-expanded:bg-button-ghost-bg-hover",
        "outline-danger":
          "border-border-default bg-bg-surface text-text-danger hover:bg-button-ghost-bg-hover aria-expanded:bg-button-ghost-bg-hover",
        "link-danger":
          "text-text-danger underline-offset-4 hover:underline",
      },
      size: {
        default:
          "h-9 gap-2 px-6 text-body-sm has-data-[icon=inline-end]:pr-4 has-data-[icon=inline-start]:pl-4",
        xs: "h-7 gap-1 px-3 text-caption [&_svg:not([class*='size-'])]:size-3",
        sm: "h-8 gap-1.5 px-4 text-body-sm [&_svg:not([class*='size-'])]:size-3.5",
        lg: "h-11 gap-2 px-8 text-body has-data-[icon=inline-end]:pr-5 has-data-[icon=inline-start]:pl-5",
        icon: "size-9",
        "icon-xs": "size-7 [&_svg:not([class*='size-'])]:size-3",
        "icon-sm": "size-8 [&_svg:not([class*='size-'])]:size-3.5",
        "icon-lg": "size-11",
        /* Dense text button. Callers were overriding xs (h-7 px-3) with h-6 px-1.5. */
        tight: "h-6 gap-1 px-1.5 text-caption [&_svg:not([class*='size-'])]:size-3",
        /* Inline link in a text row. xs padding would inset the label. */
        inline: "h-7 gap-1 px-0 text-caption [&_svg:not([class*='size-'])]:size-3",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

type ButtonProps = React.ComponentProps<typeof ButtonPrimitive> &
  VariantProps<typeof buttonVariants> & {
    /** Merge the button onto the single child element, such as a Next.js link. */
    asChild?: boolean;
    /**
     * Base UI used this to render an anchor through `asChild`. UI SDK's
     * `render` already does that, so the prop is accepted and dropped.
     */
    nativeButton?: boolean;
  };

function Button({
  className,
  variant = "default",
  size = "default",
  asChild = false,
  nativeButton: _nativeButton,
  children,
  render,
  ...props
}: ButtonProps) {
  const classes = cn(buttonVariants({ variant, size, className }));

  if (render != null) {
    return (
      <ButtonPrimitive
        data-slot="button"
        className={classes}
        render={render}
        {...props}
      >
        {children}
      </ButtonPrimitive>
    );
  }

  if (asChild && React.isValidElement(children)) {
    return (
      <ButtonPrimitive
        data-slot="button"
        className={classes}
        render={children as React.ReactElement}
        {...props}
      />
    );
  }

  return (
    <ButtonPrimitive data-slot="button" className={classes} {...props}>
      {children}
    </ButtonPrimitive>
  );
}

export { Button, buttonVariants };
export type { ButtonProps };
