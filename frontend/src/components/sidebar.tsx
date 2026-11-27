"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpen,
  FolderGit2,
  Gauge,
  GitPullRequestArrow,
  Boxes,
  Inbox,
  ListChecks,
  ChevronsUpDown,
  Users,
  LogOut,
  Menu,
  MessageSquare,
  MessageSquareText,
  Settings,
  Target,
  type LucideIcon,
} from "lucide-react";
import { useSession, signOut } from "@/lib/auth/client";
import { Button } from "@/components/ui/button";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { ProjectPicker } from "@/components/project-picker";
import { ThemeMenuItems } from "@/components/theme-toggle";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
}

/** Same destinations as before, grouped so the rail can be scanned in three passes. */
const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: "Work",
    items: [
      { href: "/chat", label: "Chat", icon: MessageSquare },
      { href: "/todos", label: "Todos", icon: ListChecks },
      { href: "/library", label: "Library", icon: BookOpen },
      { href: "/projects", label: "Projects", icon: Boxes },
    ],
  },
  {
    label: "Code",
    items: [
      { href: "/repos", label: "Repositories", icon: FolderGit2 },
      { href: "/reviews", label: "Reviews", icon: GitPullRequestArrow },
      { href: "/transcripts", label: "Sessions", icon: MessageSquareText },
      { href: "/productivity", label: "Productivity", icon: Gauge },
    ],
  },
  {
    label: "Network",
    items: [
      { href: "/sales", label: "Sales", icon: Target },
      { href: "/inquiries", label: "Inquiries", icon: Inbox },
      { href: "/leads", label: "Leads", icon: Users },
    ],
  },
];

function isCurrent(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(href + "/");
}

function NeuraWordmark() {
  return (
    <span className="flex items-center gap-2">
      <img
        src="/brand/neura-logo.svg"
        alt=""
        width={320}
        height={224}
        className="h-5 w-auto"
      />
      <span className="font-heading text-h5 text-foreground">Neura</span>
    </span>
  );
}

function NavLink({
  item,
  pathname,
  onNavigate,
}: {
  item: NavItem;
  pathname: string;
  onNavigate?: () => void;
}) {
  const active = isCurrent(pathname, item.href);
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative flex min-h-8 items-center gap-2 rounded-md border border-foreground/70 px-2 py-1.5 text-body-sm transition-colors duration-150 ease-out",
        active
          ? "bg-foreground text-background"
          : "bg-background text-foreground hover:bg-sidebar-accent",
      )}
    >
      <Icon className="size-4 shrink-0" />
      {item.label}
    </Link>
  );
}

function AccountMenu({
  initials,
  name,
  email,
  pathname,
  onNavigate,
}: {
  initials: string;
  name?: string | null;
  email?: string | null;
  pathname: string;
  onNavigate?: () => void;
}) {
  const onSettings = isCurrent(pathname, "/settings");
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-testid="account-menu"
          aria-label={name ? `Account menu for ${name}` : "Account menu"}
          aria-current={onSettings ? "page" : undefined}
          className={cn(
            "flex min-h-8 w-full items-center gap-2 rounded-md border border-foreground/70 px-2 py-1.5 text-left font-sans outline-none focus-visible:ring-1 focus-visible:ring-ring",
            onSettings
              ? "bg-foreground text-background"
              : "bg-transparent text-sidebar-foreground hover:bg-sidebar-accent/50 data-open:bg-sidebar-accent data-popup-open:bg-sidebar-accent",
          )}
        >
          <Avatar className="size-7">
            <AvatarFallback>{initials}</AvatarFallback>
          </Avatar>
          <span className="min-w-0 flex-1">
            <span className={cn("block truncate text-body-sm", onSettings ? "text-background" : "text-foreground")}>
              {name}
            </span>
            <span className={cn("block truncate text-caption", onSettings ? "text-background/80" : "text-muted-foreground")}>
              {email}
            </span>
          </span>
          <ChevronsUpDown className={cn("size-4 shrink-0", onSettings ? "text-background" : "text-foreground")} />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" sideOffset={6}>
        <DropdownMenuItem asChild>
          <Link
            href="/settings"
            onClick={onNavigate}
            aria-current={isCurrent(pathname, "/settings") ? "page" : undefined}
          >
            <Settings />
            Settings
          </Link>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>Theme</DropdownMenuLabel>
        <ThemeMenuItems />
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onClick={async () => {
            await signOut();
            window.location.href = "/login";
          }}
        >
          <LogOut />
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { data: session } = useSession();
  const user = session?.user;

  const initials = user?.name
    ? user.name
        .split(" ")
        .map((n) => n[0])
        .join("")
        .toUpperCase()
    : "?";
  const onProjectIndex = pathname === "/projects";

  return (
    <>
      <div className="flex h-14 items-center px-4">
        <NeuraWordmark />
      </div>

      {onProjectIndex ? null : (
        <div className="px-4">
          <ProjectPicker />
        </div>
      )}

      <nav className="min-h-0 space-y-5 overflow-y-auto px-4 py-3 md:flex-1 md:overflow-y-hidden">
        {NAV_GROUPS.map((group) => (
          <div key={group.label} className="space-y-2">
            <p className="pb-1 text-xs font-medium uppercase tracking-wide text-foreground">
              {group.label}
            </p>
            {group.items.map((item) => (
              <NavLink
                key={item.href}
                item={item}
                pathname={pathname}
                onNavigate={onNavigate}
              />
            ))}
          </div>
        ))}
      </nav>

      <div className="shrink-0 border-t border-foreground/70 px-4 py-3 pb-safe-min">
        <AccountMenu
          initials={initials}
          name={user?.name}
          email={user?.email}
          pathname={pathname}
          onNavigate={onNavigate}
        />
      </div>
    </>
  );
}

function MobileTopBar() {
  const [open, setOpen] = useState(false);

  return (
    <header
      className="sticky top-0 z-40 flex h-14 shrink-0 items-center gap-2 border-b border-foreground/70 bg-sidebar px-4 pt-safe text-sidebar-foreground md:hidden"
      data-mobile-topbar
    >
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetTrigger asChild>
          <Button
            type="button"
            variant="outline-strong"
            size="icon"
            className="size-11"
            aria-label="Open navigation"
            data-testid="mobile-nav-trigger"
          >
            <Menu className="size-5" />
          </Button>
        </SheetTrigger>
        <SheetContent
          side="left"
          className="w-72 max-w-[85vw] p-0"
          aria-describedby={undefined}
        >
          <SheetTitle className="sr-only">Neura navigation</SheetTitle>
          <div
            className="flex h-full min-h-0 flex-1 flex-col bg-sidebar text-sidebar-foreground"
            data-testid="mobile-sidebar-content"
          >
            <SidebarContent onNavigate={() => setOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>
      <NeuraWordmark />
    </header>
  );
}

export function Sidebar() {
  return (
    <>
      <MobileTopBar />
      <aside
        className="hidden h-full min-h-0 w-56 shrink-0 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar text-sidebar-foreground md:flex"
        data-testid="sidebar-rail"
      >
        <SidebarContent />
      </aside>
    </>
  );
}
