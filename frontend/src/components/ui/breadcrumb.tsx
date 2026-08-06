import * as React from "react"
import { mergeProps } from "@base-ui/react/merge-props"
import { useRender } from "@base-ui/react/use-render"

import { cn } from "@/lib/utils"
import { ChevronRightIcon, MoreHorizontalIcon } from "lucide-react"

export type BreadcrumbItemDef = {
  /** Displayed label for the crumb. */
  label: React.ReactNode
  /**
   * When provided, the crumb renders as a `<BreadcrumbLink href>`. When
   * omitted, the crumb renders as the current page (non-interactive
   * `BreadcrumbPage`). The last item should usually omit `href`.
   */
  href?: string
  /**
   * Client-side navigation seam: when provided (and `href` isn't), the crumb
   * renders as a BreadcrumbLink-styled BUTTON firing this callback — for
   * state-driven trails (e.g. the FileSystem path) with no route per crumb.
   * Additive: items without it render exactly as before.
   */
  onSelect?: () => void
  /** Optional unique key; falls back to the index. */
  key?: string
}

type BreadcrumbProps = React.ComponentProps<"nav"> & {
  /**
   * Data-driven crumbs. When provided, the Breadcrumb renders a full
   * BreadcrumbList automatically with separators between crumbs.
   * Falls back to children if omitted, so existing slot composition
   * keeps working.
   */
  items?: ReadonlyArray<BreadcrumbItemDef>
  /** Override the separator node used between auto-rendered crumbs. */
  separator?: React.ReactNode
  /** Optional className applied to the auto-rendered list. */
  listClassName?: string
}

function Breadcrumb({
  className,
  items,
  separator,
  listClassName,
  children,
  ...props
}: BreadcrumbProps) {
  return (
    <nav
      aria-label="breadcrumb"
      data-slot="breadcrumb"
      className={cn(className)}
      {...props}
    >
      {items ? (
        <BreadcrumbList className={listClassName}>
          {items.map((item, index) => {
            const isLast = index === items.length - 1
            const key = item.key ?? String(index)
            return (
              <React.Fragment key={key}>
                <BreadcrumbItem>
                  {item.href != null && !isLast ? (
                    <BreadcrumbLink href={item.href}>{item.label}</BreadcrumbLink>
                  ) : item.onSelect != null && !isLast ? (
                    <BreadcrumbLink
                      render={
                        <button
                          type="button"
                          aria-label={
                            typeof item.label === "string"
                              ? item.label
                              : undefined
                          }
                          onClick={item.onSelect}
                        />
                      }
                      className="cursor-pointer"
                    >
                      {item.label}
                    </BreadcrumbLink>
                  ) : (
                    <BreadcrumbPage>{item.label}</BreadcrumbPage>
                  )}
                </BreadcrumbItem>
                {!isLast && <BreadcrumbSeparator>{separator}</BreadcrumbSeparator>}
              </React.Fragment>
            )
          })}
        </BreadcrumbList>
      ) : (
        children
      )}
    </nav>
  )
}

function BreadcrumbList({ className, ...props }: React.ComponentProps<"ol">) {
  return (
    <ol
      data-slot="breadcrumb-list"
      className={cn(
        "flex flex-wrap items-center gap-1.5 text-body-sm wrap-break-word text-muted-foreground",
        className
      )}
      {...props}
    />
  )
}

function BreadcrumbItem({ className, ...props }: React.ComponentProps<"li">) {
  return (
    <li
      data-slot="breadcrumb-item"
      className={cn("inline-flex items-center gap-1", className)}
      {...props}
    />
  )
}

function BreadcrumbLink({
  className,
  render,
  ...props
}: useRender.ComponentProps<"a">) {
  return useRender({
    defaultTagName: "a",
    props: mergeProps<"a">(
      {
        className: cn("transition-colors hover:text-foreground", className),
      },
      props
    ),
    render,
    state: {
      slot: "breadcrumb-link",
    },
  })
}

function BreadcrumbPage({ className, ...props }: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="breadcrumb-page"
      role="link"
      aria-disabled="true"
      aria-current="page"
      className={cn("font-normal text-foreground", className)}
      {...props}
    />
  )
}

function BreadcrumbSeparator({
  children,
  className,
  ...props
}: React.ComponentProps<"li">) {
  return (
    <li
      data-slot="breadcrumb-separator"
      role="presentation"
      aria-hidden="true"
      className={cn("[&>svg]:size-3.5", className)}
      {...props}
    >
      {children ?? (
        <ChevronRightIcon />
      )}
    </li>
  )
}

function BreadcrumbEllipsis({
  className,
  ...props
}: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="breadcrumb-ellipsis"
      role="presentation"
      aria-hidden="true"
      className={cn(
        "flex size-5 items-center justify-center [&>svg]:size-4",
        className
      )}
      {...props}
    >
      <MoreHorizontalIcon
      />
      <span className="sr-only">More</span>
    </span>
  )
}

export {
  Breadcrumb,
  BreadcrumbList,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbPage,
  BreadcrumbSeparator,
  BreadcrumbEllipsis,
}
