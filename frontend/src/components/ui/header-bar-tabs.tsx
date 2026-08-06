"use client"

import * as React from "react"
import type { Tabs as TabsPrimitive } from "@base-ui/react/tabs"

import { cn } from "@/lib/utils"
import { Tabs, type TabItem } from "@/components/ui/tabs"

export type { TabItem }

type TabsValue = TabsPrimitive.Tab.Value
type TabsChangeDetails = TabsPrimitive.Root.ChangeEventDetails

/**
 * State handed to a render-prop `right` cluster so a consumer can relocate its
 * own controls when the flush-left tab strip overflows (the `ViewBar` docks its
 * add-view "＋" next to Search on overflow — see `trailingControl`).
 */
export interface HeaderBarTabsRenderContext {
  /** `true` when the custom (`children`) tab strip is scrolling horizontally. */
  tabsOverflow: boolean
}

export interface HeaderBarTabsProps {
  /**
   * Data API — the simple, common case. Each item becomes a flat `h-12`
   * `default`-variant tab cell (the Figma "File Header Bar" cell: square,
   * full-height, primary text, active = pressed-grey fill). The atom owns the
   * roles + keyboard nav. Mutually exclusive with `children`.
   *
   * `org-tabs`, `import-export`, and `connectors-header-bar` all take this path.
   */
  items?: ReadonlyArray<TabItem>
  /** Controlled active value (passed straight to the `Tabs` atom). */
  value?: TabsValue
  /** Active-tab change handler (the `Tabs` atom's `onValueChange`). */
  onValueChange?: (value: TabsValue, eventDetails: TabsChangeDetails) => void

  /**
   * Custom tab-strip content — the escape hatch for consumers whose cells are
   * NOT plain `value/label` triggers (the views `ViewBar`: per-tab leading icon
   * that morphs to a config gear on hover, double-click inline rename,
   * drag-reorder). The supplied node is dropped straight into the flush-left
   * strip region, which already provides the strip's layout (`items-stretch`,
   * horizontal overflow) and the bar's auto-extended bottom rule — so a custom
   * cell only renders its OWN `h-12` body + active fill and inherits the 48px
   * chrome + bottom-stroke for free, never re-hand-rolling the bar.
   *
   * Mutually exclusive with `items`; if both are passed, `children` wins.
   *
   * Each custom cell should be a flat full-height element (`flex h-12
   * items-center …`, active = `bg-bg-surface-pressed`) — match the `Tabs` atom's
   * `default` cell so every strip reads identically (see `ViewBar.ViewTab`).
   */
  children?: React.ReactNode

  /**
   * Right cluster, flush to the bar's right edge — a `SearchField` +
   * Filter/Sort `HeaderButton`s (`connectors-header-bar`, `ViewBar`). It is
   * seated in a region that absorbs the remaining width and CONTINUES the bar's
   * bottom rule under it (replacing the old hand-written
   * `flex-1 self-stretch border-b border-border-default` filler), so no consumer
   * writes that filler again. When omitted, an empty filler still extends the
   * rule across the full width.
   *
   * May be a render function — it receives {@link HeaderBarTabsRenderContext}
   * (`tabsOverflow`) so a consumer can dock a control into the right cluster
   * ONLY when the custom tab strip overflows (the `ViewBar` add-view "＋").
   */
  right?:
    | React.ReactNode
    | ((ctx: HeaderBarTabsRenderContext) => React.ReactNode)

  /**
   * A single control that "belongs to" the tab strip (the `ViewBar` add-view
   * "＋"). It sits vertically-centered immediately AFTER the last custom cell
   * while the strip fits; when the strip OVERFLOWS it is hidden here so the
   * consumer can re-dock it in the right cluster (next to Search) via a
   * render-prop `right` keyed on `tabsOverflow` — so the create-action never
   * scrolls out of reach. Custom (`children`) path only.
   */
  trailingControl?: React.ReactNode

  /**
   * Background for the bar. Defaults to `bg-bg-canvas` (matches every existing
   * header bar — it pins over `bg-bg-canvas` content). Pass `null` to opt out.
   */
  background?: string | null

  /** Extra classes on the outer `h-12` bar wrapper. */
  className?: string

  /** Classes forwarded to the flush-left `Tabs` atom (the `items` path only). */
  tabsClassName?: string

  /** Classes for the right-cluster region (the `flex-1` filler that rules the rest). */
  rightClassName?: string
}

/**
 * The platform's canonical **header bar tabs** — the `h-12` chrome that tops a
 * board/list/settings view: a flat tab strip flush-left, the standard bottom
 * divider AUTO-EXTENDED across the full width, and an optional right cluster
 * (search + Filter/Sort) seated flush to the right edge.
 *
 * This OWNS the whole bar so callsites stop hand-rolling
 * `<div className="flex h-12 …"><Tabs …/><div className="flex-1 self-stretch
 * border-b border-border-default" /></div>` — the filler div is absorbed here.
 * It composes the `Tabs` atom (`default` variant) for the data path and exposes
 * `children` as a render hook so the views `ViewBar` plugs its icon-morph /
 * inline-rename / drag tab cells into the SAME 48px-cell + bottom-stroke chrome
 * without re-implementing it.
 *
 * Accessibility: the `items` path inherits the `Tabs` atom's tablist roles and
 * keyboard nav. The `children` path is a presentational strip — the custom cells
 * own their own semantics (e.g. `ViewTab`'s `aria-current` buttons).
 *
 * ### (a) Plain `items` consumer (org-tabs / connectors-header-bar)
 * ```tsx
 * <HeaderBarTabs
 *   items={[
 *     { value: "available", label: "Available" },
 *     { value: "connected", label: "Connected" },
 *   ]}
 *   value={tab}
 *   onValueChange={(v) => onTabChange(String(v) as ConnectorListTab)}
 *   right={
 *     <>
 *       <SearchField aria-label="Search connectors" value={query} onValueChange={onQueryChange} className="w-[180px]" />
 *       <div className="-mr-3 flex self-stretch">
 *         <HeaderButton aria-label="Filter" iconSlug="filter" dropBorders={["top", "bottom", "left", "right"]} />
 *         <HeaderButton aria-label="Sort" iconSlug="arrow-up-down" dropBorders={["top", "bottom", "left", "right"]} />
 *       </div>
 *     </>
 *   }
 * />
 * ```
 *
 * ### (b) ViewBar's custom-renderer consumer (icon-morph / rename / drag cells)
 * ```tsx
 * <HeaderBarTabs
 *   trailingControl={addViewButton}
 *   right={({ tabsOverflow }) => (
 *     <>
 *       {tabsOverflow && addViewButton}
 *       <SearchField aria-label="Search" value={search} onValueChange={onSearchChange} className="w-[180px]" />
 *     </>
 *   )}
 * >
 *   {views.map((v) => (
 *     <ViewTab
 *       key={v.id}
 *       view={v}
 *       active={v.id === activeViewId}
 *       onSelect={() => onActiveViewChange(v.id)}
 *       onConfigure={onConfigureView && (() => onConfigureView(v.id))}
 *       onRename={onRenameView && ((name) => onRenameView(v.id, name))}
 *     />
 *   ))}
 * </HeaderBarTabs>
 * ```
 * Each `ViewTab` is a flat `flex h-12 items-center …` cell (active =
 * `bg-bg-surface-pressed`); it inherits the bar's 48px height + auto bottom rule
 * from this component, so it only renders its own body. The add-view `＋`
 * (`trailingControl`) rides at the strip end while the tabs fit and re-docks
 * next to Search (`right` render-prop, keyed on `tabsOverflow`) once they don't.
 */
export function HeaderBarTabs({
  items,
  value,
  onValueChange,
  children,
  right,
  trailingControl,
  background = "bg-bg-canvas",
  className,
  tabsClassName,
  rightClassName,
}: HeaderBarTabsProps) {
  // `children` (custom cells) wins over `items` (the data path). BOTH paths let
  // the bar's own full-width `border-b` (below) be the ONE bottom rule: the
  // custom path drops bare cells into the strip region, and the `items` path
  // renders the Tabs atom with its `default`-variant list `border-b` SUPPRESSED
  // (`listClassName="border-b-0 pb-px"`, below). Why suppress rather than rely on the
  // two rules being "co-linear": `border-border-default` is a SEMI-TRANSPARENT
  // white in dark mode (`oklch(1 0 0 / 0.14)`), so two stacked 14%-alpha borders
  // composite to ~26% — a visibly brighter line under the tab strip than under
  // the single-bordered filler beside it (the design-lead dark-mode report). In
  // light mode the token is opaque, so the doubling was invisible and the old
  // "co-linear, no double-stroke" assumption held only there.
  const renderCustom = children != null

  // Overflow detection for the custom strip: a `ResizeObserver` on the
  // horizontally-scrolling tab container reports whether its content is wider
  // than its box. We measure the TABS-ONLY container (never the trailing "＋"),
  // so where the "＋" lives can't perturb the reading — the strip's available
  // width already loses the "＋"'s 32px whether it sits at the strip end OR docks
  // right (the right cluster then grows by the same 32px), so the overflow
  // threshold is identical in both states and the dock never flip-flops.
  const stripRef = React.useRef<HTMLDivElement | null>(null)
  const [tabsOverflow, setTabsOverflow] = React.useState(false)

  React.useEffect(() => {
    // Only the custom strip with a relocatable control needs this; the `items`
    // path has no docking behavior. (No reset needed in that case — nothing
    // renders `trailingControl` when it's absent, so a lingering value is inert.)
    const el = stripRef.current
    // SSR / unsupported-environment guard (jsdom/happy-dom in unit tests).
    if (
      !renderCustom ||
      trailingControl == null ||
      el == null ||
      typeof ResizeObserver === "undefined"
    ) {
      return
    }
    // 1px slack absorbs sub-pixel rounding so the dock doesn't chatter at the
    // exact fit boundary.
    const measure = () => setTabsOverflow(el.scrollWidth - el.clientWidth > 1)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [renderCustom, trailingControl, children])

  const rightContent =
    typeof right === "function" ? right({ tabsOverflow }) : right

  return (
    <div
      className={cn(
        // The bar owns the bottom rule across its FULL width — this is the
        // hand-rolled `flex-1 self-stretch border-b` filler, absorbed. This is
        // the SINGLE bottom rule for BOTH paths: the `items` Tabs atom's own
        // list `border-b` is suppressed (see `listClassName` below) so it can't
        // double up with this one (dark-mode alpha-border doubling); the custom
        // strip relies on this one.
        "flex h-12 shrink-0 items-stretch border-b border-border-default",
        background,
        className,
      )}
    >
      {renderCustom ? (
        // Flush-left strip for custom cells. The inner ref'd box scrolls the
        // TABS horizontally without promoting the cross-axis to a stray
        // y-scrollbar (CSS forces the other axis to `auto` when one is
        // non-`visible`); the "＋" rides ALONGSIDE it (never inside the scroll)
        // so it stays put, and is vertically centered in the 48px bar rather
        // than top-aligned. When the tabs overflow, the "＋" is hidden here and
        // re-docked in the right cluster (next to Search) by the consumer.
        <div className="flex min-w-0 items-stretch self-stretch">
          <div
            ref={stripRef}
            className="flex min-w-0 items-stretch overflow-x-auto overflow-y-hidden"
          >
            {children}
          </div>
          {trailingControl != null && !tabsOverflow ? (
            <div className="flex shrink-0 items-center self-stretch">
              {trailingControl}
            </div>
          ) : null}
        </div>
      ) : (
        <Tabs
          items={items}
          value={value}
          onValueChange={onValueChange}
          className={tabsClassName}
          // Suppress the default-variant list's own bottom rule — the bar's
          // full-width `border-b` above is the single continuous line. Without
          // this the two `border-border-default` strokes stack, and because that
          // token is 14%-alpha white in dark mode they composite to a brighter
          // line under the tabs than under the filler (design-lead dark report).
          listClassName="border-b-0 pb-px"
        />
      )}

      {/* Right region: absorbs the remaining width and continues the bar's
          bottom rule under the cluster (or as an empty filler when `right` is
          omitted). Replaces every consumer's hand-written filler div. */}
      <div
        className={cn(
          "flex flex-1 items-center justify-end gap-1.5 self-stretch",
          rightClassName,
        )}
      >
        {rightContent}
      </div>
    </div>
  )
}
