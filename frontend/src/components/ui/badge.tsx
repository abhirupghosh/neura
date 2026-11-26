import { mergeProps } from "@base-ui/react/merge-props"
import { useRender } from "@base-ui/react/use-render"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

const badgeVariants = cva(
  "group/badge inline-flex h-5 w-fit shrink-0 items-center justify-center gap-1 overflow-hidden rounded-4xl border border-transparent px-2 py-0.5 text-caption font-medium whitespace-nowrap transition-all focus-visible:ring-1 focus-visible:ring-button-border-focus has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 [&>svg]:pointer-events-none [&>svg]:size-3!",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground [a]:hover:bg-primary/80",
        secondary:
          "bg-secondary text-secondary-foreground [a]:hover:bg-secondary/80",
        destructive:
          "bg-destructive/10 text-destructive focus-visible:ring-destructive/20 dark:bg-destructive/20 dark:focus-visible:ring-destructive/40 [a]:hover:bg-destructive/20",
        outline:
          "border-border text-foreground [a]:hover:bg-muted [a]:hover:text-muted-foreground",
        // Outline plus a muted wash, so a chip stays visible on a dark surface.
        "outline-muted": "border-border bg-muted/40 text-foreground",
        // Neutral metadata chip: muted ink on a hairline border. Failures stay
        // on `destructive`. This is not a status color.
        quiet: "border-border/60 text-muted-foreground",
        ghost:
          "hover:bg-muted hover:text-muted-foreground dark:hover:bg-muted/50",
        link: "text-primary underline-offset-4 hover:underline",
        // Square uppercase IBM Plex Mono tag chip used on ticket cards (e.g. "6 DAYS AGO").
        meta: "bg-bg-surface text-foreground uppercase font-mono text-overline leading-[1.4] tracking-[0.22px] rounded-none px-1 py-1.5 border-0",
        // Quiet metadata badge: transparent, tertiary text, borderless (base border
        // stays transparent); keeps the base sans caption + font-medium + rounded-4xl.
        // No hover — a pure quiet label.
        muted: "bg-transparent text-text-tertiary",
        // Tone family — filled semantic status tints on the tone-* tokens; border
        // stays the base border-transparent (mirrors Card's tone family + the
        // bespoke "Approval required" pill).
        success: "bg-tone-success-bg text-tone-success-text",
        danger: "bg-tone-danger-bg text-tone-danger-text",
        warning: "bg-tone-warning-bg text-tone-warning-text",
        info: "bg-tone-info-bg text-tone-info-text",
        // Outline status chips. The filled tone-* variants above are a
        // different treatment; these match the surface token triple.
        "surface-success":
          "border-surface-success-border bg-surface-success text-surface-success-foreground",
        "surface-warning":
          "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
        "surface-error":
          "border-surface-error-border bg-surface-error text-surface-error-foreground",
        "surface-info":
          "border-surface-info-border bg-surface-info text-surface-info-foreground",
        // Interactive boxed surface pill; normal-case caption; the ONE shared button
        // focus ring (reused verbatim from button.tsx: ring-1 + ring-button-border-focus).
        // Rendered-as-button via Badge's `render` prop. The focus-visible overrides
        // win via cn()->twMerge over the base badge focus.
        chip: "h-auto cursor-pointer gap-1.5 rounded-md border-border bg-bg-surface px-2 py-1 font-normal normal-case tracking-normal text-text-secondary duration-75 hover:bg-bg-surface-hover hover:text-text-primary focus-visible:border-border focus-visible:ring-1 focus-visible:ring-button-border-focus",
        // Quiet status chip — the mono all-caps overline label recipe on a
        // subtle surface tint (NOT the heavy `secondary` fill), thin weight, and
        // roomier horizontal padding so the label breathes. Used for the
        // connector-card status ("Available" / "Coming soon"): one calm chip
        // family for the whole status axis instead of secondary-vs-outline.
        overline:
          "bg-bg-surface text-text-secondary uppercase font-mono font-normal text-overline leading-[1.4] tracking-[0.22px] rounded-none px-2 py-1 border-0",
      },
      size: {
        default: "",
        tight: "px-1 py-0",
        /* Between tight (px-1) and the base px-2. Height stays on the caller. */
        snug: "px-1.5",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

function Badge({
  className,
  variant = "default",
  size = "default",
  render,
  ...props
}: useRender.ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return useRender({
    defaultTagName: "span",
    props: mergeProps<"span">(
      {
        className: cn(badgeVariants({ variant, size }), className),
      },
      props
    ),
    render,
    state: {
      slot: "badge",
      variant,
    },
  })
}

export { Badge, badgeVariants }
