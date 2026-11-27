"use client"

import * as React from "react"
import { Tabs as TabsPrimitive } from "@base-ui/react/tabs"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

export type TabItem = {
  value: string
  label: React.ReactNode
  disabled?: boolean
}

type TabsRootProps = TabsPrimitive.Root.Props & {
  /**
   * Convenience prop for rendering an entire `<TabsList>` of triggers
   * straight from data. Each item becomes a `<TabsTrigger value={item.value}>`
   * inside an auto-rendered list. Use alongside `<TabsContent>` children
   * to provide the panel bodies, or omit panels for a presentational
   * (link-only) tab strip.
   */
  items?: ReadonlyArray<TabItem>
  /** Optional className applied to the auto-rendered list when `items` is set. */
  listClassName?: string
  /** Optional variant applied to the auto-rendered list when `items` is set. */
  listVariant?: VariantProps<typeof tabsListVariants>["variant"]
}

function Tabs({
  className,
  orientation = "horizontal",
  items,
  listClassName,
  listVariant,
  children,
  ...props
}: TabsRootProps) {
  return (
    <TabsPrimitive.Root
      data-slot="tabs"
      data-orientation={orientation}
      className={cn(
        "group/tabs flex flex-col gap-2 data-[orientation=vertical]:flex-row",
        className
      )}
      {...props}
    >
      {items ? (
        <TabsList variant={listVariant} className={listClassName}>
          {items.map((item) => (
            <TabsTrigger
              key={item.value}
              value={item.value}
              disabled={item.disabled}
            >
              {item.label}
            </TabsTrigger>
          ))}
        </TabsList>
      ) : null}
      {children}
    </TabsPrimitive.Root>
  )
}

const tabsListVariants = cva(
  "group/tabs-list inline-flex w-fit text-text-secondary group-data-vertical/tabs:h-fit group-data-vertical/tabs:flex-col",
  {
    variants: {
      variant: {
        // The view-tab strip (Figma "File Header Bar" 2838:13215, same
        // element as the ViewBar's Board/Table/List tabs): a 48px transparent
        // strip ruled below by the standard divider; cells are flat, square,
        // and full-height — only the ACTIVE cell fills (pressed grey).
        default:
          "h-12 items-stretch justify-start rounded-none border-b border-border-default p-0 group-data-vertical/tabs:h-fit",
        // The in-panel tab strip (NOT a header bar) — the Assistant sidebar
        // mode switcher + the contacts profile sub-tabs. Same flat view-tab
        // cells as `default`, but the strip spans the FULL width (rules run
        // edge-to-edge) and is bounded by a stroke on BOTH top and bottom. Place
        // it flush; a consumer inside a padded panel escapes with
        // `-mx-4 w-[calc(100%+2rem)]`, and one directly under a bordered header
        // drops the now-redundant top rule with `border-t-0`.
        panel:
          "flex h-9 w-full items-stretch justify-start overflow-x-auto rounded-none border-t border-b border-border-default p-0 group-data-vertical/tabs:h-fit",
        line: "h-9 items-center justify-center gap-1 rounded-none bg-transparent p-[3px] group-data-vertical/tabs:h-fit",
        boxed:
          "h-11 items-center justify-start gap-2 bg-transparent p-0 md:h-10",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

type TabsListProps = TabsPrimitive.List.Props &
  VariantProps<typeof tabsListVariants> & {
    /**
     * Full-bleed the `panel` strip edge-to-edge out of a padded container.
     * Applies the `-mx-4 w-[calc(100%+2rem)]` escape so a consumer inside a
     * `p-4` `SidePanel` doesn't hand-write it — the strip + its top/bottom
     * rules then run flush to the panel's edges. No-op on other variants.
     * Defaults to `false` (no change for current users).
     */
    bleed?: boolean
  }

function TabsList({
  className,
  variant = "default",
  bleed = false,
  ...props
}: TabsListProps) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      data-variant={variant}
      className={cn(
        tabsListVariants({ variant }),
        bleed && variant === "panel" && "-mx-4 w-[calc(100%+2rem)]",
        className
      )}
      {...props}
    />
  )
}

function TabsTrigger({ className, ...props }: TabsPrimitive.Tab.Props) {
  return (
    <TabsPrimitive.Tab
      data-slot="tabs-trigger"
      className={cn(
        "relative inline-flex items-center gap-1.5 whitespace-nowrap transition-colors focus-visible:outline-1 focus-visible:-outline-offset-1 focus-visible:outline-button-border-focus disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 group-data-vertical/tabs:w-full group-data-vertical/tabs:justify-start [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
        // default variant — the view-tab cell (Figma 2838:13215, the same
        // element as the ViewBar's Board/Table/List tabs): flat, square,
        // full-height, body sans label with symmetric 12px padding, primary
        // text in BOTH states; only the background flips — active =
        // pressed-grey fill, rest transparent with the standard hover wash.
        "group-data-[variant=default]/tabs-list:justify-start group-data-[variant=default]/tabs-list:rounded-none group-data-[variant=default]/tabs-list:px-3 group-data-[variant=default]/tabs-list:text-body group-data-[variant=default]/tabs-list:text-text-primary group-data-[variant=default]/tabs-list:data-active:bg-bg-surface-pressed group-data-[variant=default]/tabs-list:not-data-active:hover:bg-bg-surface-pressed",
        // panel variant — identical flat cells to `default` so it reads as the
        // same tab used elsewhere; only the list chrome (full-width + top/bottom
        // rules) differs.
        "group-data-[variant=panel]/tabs-list:justify-start group-data-[variant=panel]/tabs-list:rounded-none group-data-[variant=panel]/tabs-list:px-3 group-data-[variant=panel]/tabs-list:text-body group-data-[variant=panel]/tabs-list:text-text-primary group-data-[variant=panel]/tabs-list:data-active:bg-bg-surface-pressed group-data-[variant=panel]/tabs-list:not-data-active:hover:bg-bg-surface-pressed",
        // line variant — the underline tab strip (kept for future use; mono
        // header type).
        "group-data-[variant=line]/tabs-list:font-mono group-data-[variant=line]/tabs-list:text-label",
        "group-data-[variant=line]/tabs-list:h-[calc(100%-1px)] group-data-[variant=line]/tabs-list:flex-1 group-data-[variant=line]/tabs-list:justify-center group-data-[variant=line]/tabs-list:rounded-sm group-data-[variant=line]/tabs-list:px-3 group-data-[variant=line]/tabs-list:py-1 group-data-[variant=line]/tabs-list:text-text-secondary group-data-[variant=line]/tabs-list:hover:text-text-primary group-data-[variant=line]/tabs-list:data-active:text-text-primary",
        "group-data-[variant=line]/tabs-list:after:absolute group-data-[variant=line]/tabs-list:after:bg-text-primary group-data-[variant=line]/tabs-list:after:opacity-0 group-data-[variant=line]/tabs-list:after:transition-opacity group-data-[variant=line]/tabs-list:group-data-horizontal/tabs:after:inset-x-0 group-data-[variant=line]/tabs-list:group-data-horizontal/tabs:after:bottom-[-5px] group-data-[variant=line]/tabs-list:group-data-horizontal/tabs:after:h-0.5 group-data-[variant=line]/tabs-list:group-data-vertical/tabs:after:inset-y-0 group-data-[variant=line]/tabs-list:group-data-vertical/tabs:after:-right-1 group-data-[variant=line]/tabs-list:group-data-vertical/tabs:after:w-0.5 group-data-[variant=line]/tabs-list:data-active:after:opacity-100",
        "group-data-[variant=boxed]/tabs-list:h-11 group-data-[variant=boxed]/tabs-list:flex-none group-data-[variant=boxed]/tabs-list:justify-start group-data-[variant=boxed]/tabs-list:rounded-md group-data-[variant=boxed]/tabs-list:border group-data-[variant=boxed]/tabs-list:border-foreground/70 group-data-[variant=boxed]/tabs-list:bg-background group-data-[variant=boxed]/tabs-list:px-3 group-data-[variant=boxed]/tabs-list:font-sans group-data-[variant=boxed]/tabs-list:text-sm group-data-[variant=boxed]/tabs-list:font-medium group-data-[variant=boxed]/tabs-list:text-foreground group-data-[variant=boxed]/tabs-list:data-active:bg-foreground group-data-[variant=boxed]/tabs-list:data-active:text-background group-data-[variant=boxed]/tabs-list:md:h-10",
        className
      )}
      {...props}
    />
  )
}

function TabsContent({ className, ...props }: TabsPrimitive.Panel.Props) {
  return (
    <TabsPrimitive.Panel
      data-slot="tabs-content"
      className={cn("flex-1 text-body-sm outline-none", className)}
      {...props}
    />
  )
}

export { Tabs, TabsList, TabsTrigger, TabsContent, tabsListVariants }
