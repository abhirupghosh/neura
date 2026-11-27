"use client"

import * as React from "react"
import { Select as SelectPrimitive } from "@base-ui/react/select"

import { cn } from "@/lib/utils"
import { popupSurfaceClassName } from "@/components/ui/popup-surface-class"
import { ChevronDownIcon, CheckIcon, ChevronUpIcon } from "lucide-react"

/**
 * Public re-export of base-ui's `Select.Root`. Used by callers that compose
 * the Select compound themselves (`<SelectRoot><SelectTrigger/>…`). Kept
 * alongside the convenience `Select` wrapper below so existing
 * compositional callsites (chart-area-interactive, data-table, the
 * preview renderer's select-adapter) keep working without edits when they
 * import `Select` and treat it as the Root — the wrapper passes through
 * to `SelectPrimitive.Root` whenever `children` are present.
 */
const SelectRoot = SelectPrimitive.Root

export type SelectOption = { value: string; label: string }

type SelectWrapperOwnProps = {
  /** When set, the wrapper composes the full Trigger/Content/Items tree. */
  options?: ReadonlyArray<SelectOption>
  /** Placeholder text shown when no value is selected. */
  placeholder?: string
  /** Optional id forwarded to the trigger so external labels can `htmlFor` it. */
  id?: string
  /**
   * Accessible name forwarded to the trigger button. Required when the Select
   * has no associated visible `<FieldLabel htmlFor>` (e.g. a bare table-cell
   * picker) — otherwise the trigger has no accessible name.
   */
  "aria-label"?: string
  /** className forwarded to the trigger when rendering as the wrapper. */
  className?: string
  /**
   * Forwarded to the trigger so an invalid field paints the danger border/ring
   * (the trigger's `aria-invalid:` styles) and is announced to assistive tech.
   * Lands on the rendered trigger element, not the non-rendering Root.
   */
  "aria-invalid"?: boolean
  /** Forwarded to the trigger to point at a colocated error message. */
  "aria-describedby"?: string
  /**
   * Trigger height, forwarded to the rendered `SelectTrigger` in the
   * `options` (data-driven) mode. `sm` (h-8) for dense rails like the
   * view-config pickers; `default` (h-9) elsewhere. Ignored in
   * compositional mode (the caller owns the trigger).
   */
  size?: "sm" | "default"
  /**
   * Trigger frame, forwarded to the rendered `SelectTrigger` in the
   * `options` (data-driven) mode. `default` is the bordered field; `ghost`
   * is borderless/transparent header chrome that paints the platform ghost
   * wash on hover/press (see `SelectTrigger`). `contrast` keeps the field
   * and draws the frame in foreground ink so it separates from the page.
   * Ignored in compositional mode (the caller owns the trigger).
   */
  variant?: "default" | "ghost" | "contrast"
}

type SelectProps<Value, Multiple extends boolean | undefined = false> =
  & SelectWrapperOwnProps
  & Omit<SelectPrimitive.Root.Props<Value, Multiple>, "children">
  & { children?: React.ReactNode }

/**
 * Convenience-vs-compositional Select.
 *
 * - When given `children` (compositional usage): behaves exactly like
 *   `SelectPrimitive.Root` — pass through. Existing dashboard blocks +
 *   the preview renderer keep working without edits.
 * - When given `options` (data-driven usage): composes the full
 *   Trigger → Value → Content → Items tree itself, so the codegen can
 *   emit a single `<Select name=… options=[…] placeholder=…/>` element
 *   from DB-driven `props_override` without owning the compound.
 *
 * 0.3.5 — added the wrapper branch. Previously the published
 * `Select` atom was a bare re-export of `SelectPrimitive.Root`, which
 * renders nothing without children — so screens emitted by the codegen
 * (e.g. onboarding-profile-main's role select) rendered an empty slot.
 */
function Select<Value, Multiple extends boolean | undefined = false>({
  children,
  options,
  placeholder,
  id,
  className,
  "aria-label": ariaLabel,
  "aria-invalid": ariaInvalid,
  "aria-describedby": ariaDescribedby,
  size,
  variant,
  ...rootProps
}: SelectProps<Value, Multiple>) {
  if (children !== undefined) {
    return (
      <SelectPrimitive.Root<Value, Multiple> {...rootProps}>
        {children}
      </SelectPrimitive.Root>
    )
  }
  return (
    <SelectPrimitive.Root<Value, Multiple> {...rootProps} items={options}>
      <SelectTrigger
        className={className}
        id={id}
        size={size}
        variant={variant}
        aria-label={ariaLabel}
        aria-invalid={ariaInvalid}
        aria-describedby={ariaDescribedby}
      >
        <SelectValue placeholder={placeholder ?? "Select…"} />
      </SelectTrigger>
      {Array.isArray(options) && options.length > 0 ? (
        <SelectContent>
          {options.map((opt) => (
            <SelectItem key={opt.value} value={opt.value}>
              {opt.label}
            </SelectItem>
          ))}
        </SelectContent>
      ) : null}
    </SelectPrimitive.Root>
  )
}

function SelectGroup({ className, ...props }: SelectPrimitive.Group.Props) {
  return (
    <SelectPrimitive.Group
      data-slot="select-group"
      className={cn("scroll-my-1 p-1", className)}
      {...props}
    />
  )
}

function SelectValue({ className, ...props }: SelectPrimitive.Value.Props) {
  return (
    <SelectPrimitive.Value
      data-slot="select-value"
      className={cn("flex flex-1 text-left", className)}
      {...props}
    />
  )
}

function SelectTrigger({
  className,
  size = "default",
  variant = "default",
  children,
  ...props
}: SelectPrimitive.Trigger.Props & {
  size?: "sm" | "default"
  /**
   * Trigger frame. `default` — the bordered, filled field. `ghost` —
   * borderless/transparent at rest, painting the platform ghost wash on
   * hover/press and while the popup is open (matching the ghost `Button` +
   * `HeaderButton` chrome), so a Select reads as quiet header chrome rather
   * than a form field. Same height, typography, chevron, and focus recipe as
   * `default` — only the resting frame changes.
   */
  variant?: "default" | "ghost" | "contrast"
}) {
  return (
    <SelectPrimitive.Trigger
      data-slot="select-trigger"
      data-size={size}
      className={cn(
        "flex w-full items-center justify-between gap-2",
        variant === "ghost"
          ? "border border-transparent bg-transparent enabled:hover:bg-button-ghost-bg-hover enabled:active:bg-button-ghost-bg-active data-[popup-open]:bg-button-ghost-bg-hover"
          : variant === "contrast"
            ? "border border-foreground/70 bg-bg-surface [&_svg]:text-foreground"
            : "border border-border-default bg-bg-surface",
        "px-3 text-body-sm text-text-primary whitespace-nowrap transition-colors outline-none select-none focus-visible:ring-1 focus-visible:ring-button-border-focus disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-tone-danger-text aria-invalid:ring-1 aria-invalid:ring-tone-danger-text/40 data-placeholder:text-text-tertiary data-[size=default]:h-9 data-[size=sm]:h-8 *:data-[slot=select-value]:line-clamp-1 *:data-[slot=select-value]:flex *:data-[slot=select-value]:items-center *:data-[slot=select-value]:gap-1.5 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon
        render={
          <ChevronDownIcon className="pointer-events-none size-4 text-text-tertiary" />
        }
      />
    </SelectPrimitive.Trigger>
  )
}

function SelectContent({
  className,
  children,
  side = "bottom",
  sideOffset = 4,
  align = "center",
  alignOffset = 0,
  alignItemWithTrigger = true,
  ...props
}: SelectPrimitive.Popup.Props &
  Pick<
    SelectPrimitive.Positioner.Props,
    "align" | "alignOffset" | "side" | "sideOffset" | "alignItemWithTrigger"
  >) {
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Positioner
        side={side}
        sideOffset={sideOffset}
        align={align}
        alignOffset={alignOffset}
        alignItemWithTrigger={alignItemWithTrigger}
        className="isolate z-50"
      >
        <SelectPrimitive.Popup
          data-slot="select-content"
          data-align-trigger={alignItemWithTrigger}
          className={cn(popupSurfaceClassName, "relative isolate z-50 max-h-(--available-height) w-(--anchor-width) min-w-36 origin-(--transform-origin) overflow-x-hidden overflow-y-auto duration-100 data-[align-trigger=true]:animate-none data-[side=bottom]:slide-in-from-top-2 data-[side=inline-end]:slide-in-from-left-2 data-[side=inline-start]:slide-in-from-right-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95", className )}
          {...props}
        >
          <SelectScrollUpButton />
          <SelectPrimitive.List>{children}</SelectPrimitive.List>
          <SelectScrollDownButton />
        </SelectPrimitive.Popup>
      </SelectPrimitive.Positioner>
    </SelectPrimitive.Portal>
  )
}

function SelectLabel({
  className,
  ...props
}: SelectPrimitive.GroupLabel.Props) {
  return (
    <SelectPrimitive.GroupLabel
      data-slot="select-label"
      className={cn("px-2 py-1 font-mono text-caption text-text-tertiary", className)}
      {...props}
    />
  )
}

function SelectItem({
  className,
  children,
  ...props
}: SelectPrimitive.Item.Props) {
  return (
    <SelectPrimitive.Item
      data-slot="select-item"
      className={cn(
        "relative flex w-full cursor-default items-center gap-2 py-1.5 pr-8 pl-3 text-body-sm text-text-primary outline-hidden select-none focus:bg-bg-surface-hover data-disabled:pointer-events-none data-disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4 *:[span]:last:flex *:[span]:last:items-center *:[span]:last:gap-2",
        className
      )}
      {...props}
    >
      <SelectPrimitive.ItemText className="flex flex-1 shrink-0 gap-2 whitespace-nowrap">
        {children}
      </SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator
        render={
          <span className="pointer-events-none absolute right-2 flex size-4 items-center justify-center" />
        }
      >
        <CheckIcon className="pointer-events-none" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  )
}

function SelectSeparator({
  className,
  ...props
}: SelectPrimitive.Separator.Props) {
  return (
    <SelectPrimitive.Separator
      data-slot="select-separator"
      className={cn("pointer-events-none -mx-1 my-1 h-px bg-border-default", className)}
      {...props}
    />
  )
}

function SelectScrollUpButton({
  className,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.ScrollUpArrow>) {
  return (
    <SelectPrimitive.ScrollUpArrow
      data-slot="select-scroll-up-button"
      className={cn(
        "top-0 z-10 flex w-full cursor-default items-center justify-center bg-bg-surface py-1 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    >
      <ChevronUpIcon
      />
    </SelectPrimitive.ScrollUpArrow>
  )
}

function SelectScrollDownButton({
  className,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.ScrollDownArrow>) {
  return (
    <SelectPrimitive.ScrollDownArrow
      data-slot="select-scroll-down-button"
      className={cn(
        "bottom-0 z-10 flex w-full cursor-default items-center justify-center bg-bg-surface py-1 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    >
      <ChevronDownIcon
      />
    </SelectPrimitive.ScrollDownArrow>
  )
}

export {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectRoot,
  SelectScrollDownButton,
  SelectScrollUpButton,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
}
