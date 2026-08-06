"use client"

import * as React from "react"
import {
  TicketIcon,
  MessageCircleIcon,
  Building2Icon,
  PanelRightOpenIcon,
  PanelRightCloseIcon,
  PanelLeftIcon,
  PanelLeftOpenIcon,
  PanelLeftCloseIcon,
  PlusIcon,
  MinusIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  ChevronLeftIcon,
  ChevronUpIcon,
  ArrowRightIcon,
  ArrowLeftIcon,
  ArrowUpIcon,
  ArrowDownIcon,
  FileIcon,
  FileTextIcon,
  FileSpreadsheetIcon,
  FileImageIcon,
  FileCodeIcon,
  FolderIcon,
  FolderOpenIcon,
  BookOpenIcon,
  ShieldCheckIcon,
  BrainIcon,
  CableIcon,
  DatabaseIcon,
  SettingsIcon,
  LogOutIcon,
  LogInIcon,
  XIcon,
  CheckIcon,
  SearchIcon,
  FilterIcon,
  StarIcon,
  AlertCircleIcon,
  AlertTriangleIcon,
  InfoIcon,
  HelpCircleIcon,
  CircleIcon,
  CircleCheckIcon,
  Loader2Icon,
  MoreHorizontalIcon,
  MoreVerticalIcon,
  EyeIcon,
  EyeOffIcon,
  EditIcon,
  Edit2Icon,
  Edit3Icon,
  TrashIcon,
  Trash2Icon,
  MailIcon,
  PhoneIcon,
  UserIcon,
  UsersIcon,
  HomeIcon,
  InboxIcon,
  BellIcon,
  CalendarIcon,
  ClockIcon,
  TagIcon,
  TagsIcon,
  BookmarkIcon,
  DownloadIcon,
  UploadIcon,
  ExternalLinkIcon,
  LinkIcon,
  RefreshCwIcon,
  RotateCwIcon,
  Share2Icon,
  LockIcon,
  ZapIcon,
  ActivityIcon,
  SparklesIcon,
  GlobeIcon,
  SunIcon,
  MoonIcon,
  LayoutGridIcon,
  TableIcon,
  ListIcon,
  Columns3Icon,
  KanbanSquareIcon,
  FlagIcon,
  BotIcon,
  PlugIcon,
  MapPinIcon,
  SendHorizonalIcon,
  SlidersHorizontalIcon,
  Settings2Icon,
  PencilIcon,
  CreditCardIcon,
  KeyRoundIcon,
  SearchXIcon,
  OctagonXIcon,
  ArrowUpDownIcon,
  type LucideIcon,
} from "lucide-react"

/**
 * Map of stable kebab-case icon slugs → lucide-react icon components. This
 * is the bridge between DB-stored `props_override.iconSlug` strings and the
 * actual React icon component. Add entries as new slugs appear in seed data.
 *
 * Slug convention: lowercase + kebab-case + drop the `-icon` suffix (e.g.
 * `MessageCircleIcon` → `"message-circle"`, `PanelRightOpenIcon` →
 * `"panel-right-open"`). Keep the registry alphabetised within logical
 * clusters so additions are easy to audit.
 */
export type IconSlug =
  | "ticket"
  | "message-circle"
  | "building-2"
  | "panel-right-open"
  | "panel-right-close"
  | "panel-left"
  | "panel-left-open"
  | "panel-left-close"
  | "plus"
  | "minus"
  | "chevron-down"
  | "chevron-right"
  | "chevron-left"
  | "chevron-up"
  | "arrow-right"
  | "arrow-left"
  | "arrow-up"
  | "arrow-down"
  | "file"
  | "file-text"
  | "file-spreadsheet"
  | "file-image"
  | "file-code"
  | "folder"
  | "folder-open"
  | "book-open"
  | "shield-check"
  | "brain"
  | "cable"
  | "database"
  | "settings"
  | "log-out"
  | "log-in"
  | "x"
  | "check"
  | "search"
  | "filter"
  | "star"
  | "alert-circle"
  | "alert-triangle"
  | "info"
  | "help-circle"
  | "circle"
  | "circle-check"
  | "loader-2"
  | "more-horizontal"
  | "more-vertical"
  | "eye"
  | "eye-off"
  | "edit"
  | "edit-2"
  | "edit-3"
  | "trash"
  | "trash-2"
  | "mail"
  | "phone"
  | "user"
  | "users"
  | "home"
  | "inbox"
  | "bell"
  | "calendar"
  | "clock"
  | "tag"
  | "tags"
  | "bookmark"
  | "download"
  | "upload"
  | "external-link"
  | "link"
  | "refresh-cw"
  | "rotate-cw"
  | "share-2"
  | "lock"
  | "zap"
  | "activity"
  | "sparkles"
  | "globe"
  | "sun"
  | "moon"
  | "layout-grid"
  | "table"
  | "list"
  | "columns-3"
  | "kanban-square"
  | "flag"
  | "bot"
  | "plug"
  | "map-pin"
  | "send-horizontal"
  | "sliders-horizontal"
  | "settings-2"
  | "pencil"
  | "credit-card"
  | "key-round"
  | "search-x"
  | "octagon-x"
  | "arrow-up-down"

const REGISTRY: Record<IconSlug, LucideIcon> = {
  ticket: TicketIcon,
  "message-circle": MessageCircleIcon,
  "building-2": Building2Icon,
  "panel-right-open": PanelRightOpenIcon,
  "panel-right-close": PanelRightCloseIcon,
  "panel-left": PanelLeftIcon,
  "panel-left-open": PanelLeftOpenIcon,
  "panel-left-close": PanelLeftCloseIcon,
  plus: PlusIcon,
  minus: MinusIcon,
  "chevron-down": ChevronDownIcon,
  "chevron-right": ChevronRightIcon,
  "chevron-left": ChevronLeftIcon,
  "chevron-up": ChevronUpIcon,
  "arrow-right": ArrowRightIcon,
  "arrow-left": ArrowLeftIcon,
  "arrow-up": ArrowUpIcon,
  "arrow-down": ArrowDownIcon,
  file: FileIcon,
  "file-text": FileTextIcon,
  "file-spreadsheet": FileSpreadsheetIcon,
  "file-image": FileImageIcon,
  "file-code": FileCodeIcon,
  folder: FolderIcon,
  "folder-open": FolderOpenIcon,
  "book-open": BookOpenIcon,
  "shield-check": ShieldCheckIcon,
  brain: BrainIcon,
  cable: CableIcon,
  database: DatabaseIcon,
  settings: SettingsIcon,
  "log-out": LogOutIcon,
  "log-in": LogInIcon,
  x: XIcon,
  check: CheckIcon,
  search: SearchIcon,
  filter: FilterIcon,
  star: StarIcon,
  "alert-circle": AlertCircleIcon,
  "alert-triangle": AlertTriangleIcon,
  info: InfoIcon,
  "help-circle": HelpCircleIcon,
  circle: CircleIcon,
  "circle-check": CircleCheckIcon,
  "loader-2": Loader2Icon,
  "more-horizontal": MoreHorizontalIcon,
  "more-vertical": MoreVerticalIcon,
  eye: EyeIcon,
  "eye-off": EyeOffIcon,
  edit: EditIcon,
  "edit-2": Edit2Icon,
  "edit-3": Edit3Icon,
  trash: TrashIcon,
  "trash-2": Trash2Icon,
  mail: MailIcon,
  phone: PhoneIcon,
  user: UserIcon,
  users: UsersIcon,
  home: HomeIcon,
  inbox: InboxIcon,
  bell: BellIcon,
  calendar: CalendarIcon,
  clock: ClockIcon,
  tag: TagIcon,
  tags: TagsIcon,
  bookmark: BookmarkIcon,
  download: DownloadIcon,
  upload: UploadIcon,
  "external-link": ExternalLinkIcon,
  link: LinkIcon,
  "refresh-cw": RefreshCwIcon,
  "rotate-cw": RotateCwIcon,
  "share-2": Share2Icon,
  lock: LockIcon,
  zap: ZapIcon,
  activity: ActivityIcon,
  sparkles: SparklesIcon,
  globe: GlobeIcon,
  sun: SunIcon,
  moon: MoonIcon,
  "layout-grid": LayoutGridIcon,
  table: TableIcon,
  list: ListIcon,
  "columns-3": Columns3Icon,
  "kanban-square": KanbanSquareIcon,
  flag: FlagIcon,
  bot: BotIcon,
  plug: PlugIcon,
  "map-pin": MapPinIcon,
  "send-horizontal": SendHorizonalIcon,
  "sliders-horizontal": SlidersHorizontalIcon,
  "settings-2": Settings2Icon,
  pencil: PencilIcon,
  "credit-card": CreditCardIcon,
  "key-round": KeyRoundIcon,
  "search-x": SearchXIcon,
  "octagon-x": OctagonXIcon,
  "arrow-up-down": ArrowUpDownIcon,
}

export type IconRenderProps = {
  /** Stable kebab-case slug. Must exist in the registry; otherwise fallback renders. */
  slug?: string | null
  className?: string
  /** Pixel size of the icon. Lucide accepts string or number; we pass through. */
  size?: number | string
  /**
   * Lucide stroke width (in the 24px viewbox). Omit for lucide's default (2).
   * Pass a thinner value on larger icons to keep the ABSOLUTE stroke constant
   * across sizes (a 20px icon at 1.6 matches a 16px icon at 2).
   */
  strokeWidth?: number
  /** Rendered when slug is missing or unknown. Default: null. */
  fallback?: React.ReactNode
  /** Mirror `aria-hidden` to the underlying SVG when icon is decorative. */
  "aria-hidden"?: React.AriaAttributes["aria-hidden"]
  /** Accessible label when the icon stands alone (e.g. inside an icon-only button). */
  "aria-label"?: string
}

/**
 * Lookup + render a lucide-react icon by stable slug. Returns the fallback
 * (default null) when the slug is missing or unregistered, and warns in dev
 * so unmapped slugs surface fast.
 */
export function Icon({
  slug,
  className,
  size = 16,
  strokeWidth,
  fallback = null,
  ...aria
}: IconRenderProps) {
  if (!slug) return <>{fallback}</>
  const Component = REGISTRY[slug as IconSlug]
  if (!Component) {
    if (typeof console !== "undefined" && process.env.NODE_ENV !== "production") {
      console.warn(
        `[Icon] Unknown slug "${slug}"; falling back. Add it to src/components/ui/icon-registry.ts.`
      )
    }
    return <>{fallback}</>
  }
  // Keep the ABSOLUTE stroke constant across sizes. Lucide's stroke width is
  // measured in the 24px viewBox, so a fixed strokeWidth renders visibly
  // heavier as the icon grows (a 24px glyph at 2 is ~2px; a 12px glyph is
  // ~1px). `32 / size` yields a constant ~1.33px absolute stroke at every
  // size (matching a 16px glyph at lucide's default 2). An explicit
  // `strokeWidth` still wins; string sizes fall back to lucide's default.
  const resolvedStroke =
    strokeWidth ?? (typeof size === "number" ? 32 / size : undefined)
  return (
    <Component
      className={className}
      size={size}
      strokeWidth={resolvedStroke}
      {...aria}
    />
  )
}

/** Convenience: returns true if the slug is registered. */
export function hasIcon(slug?: string | null): boolean {
  if (!slug) return false
  return Object.prototype.hasOwnProperty.call(REGISTRY, slug)
}
