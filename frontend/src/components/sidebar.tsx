"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BookOpen,
  FolderGit2,
  Gauge,
  GitPullRequestArrow,
  Inbox,
  ListChecks,
  Users,
  LogOut,
  Menu,
  MessageSquare,
  MessageSquareText,
  Settings,
  Target,
} from "lucide-react";
import { useSession, signOut } from "@/lib/auth/client";
import { Button } from "@/components/ui/button";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Separator } from "@/components/ui/separator";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { ProjectPicker } from "@/components/project-picker";
import { ThemeToggle } from "@/components/theme-toggle";
import { cn } from "@/lib/utils";

/** Deployment-plane global nav (project 029). Legacy surfaces stay routable until later PRs. */
const GLOBAL_NAV_ITEMS = [
  { href: "/chat", label: "Chat", icon: MessageSquare },
  { href: "/todos", label: "Todos", icon: ListChecks },
  { href: "/repos", label: "Repositories", icon: FolderGit2 },
  { href: "/reviews", label: "Reviews", icon: GitPullRequestArrow },
  { href: "/sales", label: "Sales", icon: Target },
  { href: "/inquiries", label: "Inquiries", icon: Inbox },
  { href: "/leads", label: "Leads", icon: Users },
  { href: "/transcripts", label: "Sessions", icon: MessageSquareText },
  { href: "/productivity", label: "Productivity", icon: Gauge },
  { href: "/library", label: "Library", icon: BookOpen },
  { href: "/settings", label: "Settings", icon: Settings },
];

function NeuraWordmark() {
  return (
    <div className="flex items-center gap-2">
      <div className="flex size-8 items-center justify-center rounded-lg bg-foreground text-background text-sm font-bold">
        N
      </div>
      <span className="font-heading text-h6 text-text-primary">Neura</span>
    </div>
  );
}

/**
 * Sidebar nav contents, rendered identically inside the desktop rail and
 * the mobile Sheet. Receives an `onNavigate` callback so the mobile Sheet
 * can close itself after a link is followed.
 */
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

  return (
    <>
      {/* Logo */}
      <div className="flex h-14 items-center gap-2 px-4">
        <NeuraWordmark />
      </div>

      <Separator />

      {/* Project Picker */}
      <div className="p-2">
        <ProjectPicker />
      </div>

      <Separator />

      {/* Primary navigation (project sections live in the in-project tab bar) */}
      <nav className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 py-3">
        {GLOBAL_NAV_ITEMS.map((item) => {
          const isActive =
            pathname === item.href || pathname.startsWith(item.href + "/");
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onNavigate}
              aria-current={isActive ? "page" : undefined}
              className={cn(
                "relative flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors duration-150 ease-out",
                isActive
                  ? "feel-nav-active bg-sidebar-accent text-sidebar-accent-foreground"
                  : "text-sidebar-foreground/70 hover:bg-sidebar-accent/50 hover:text-sidebar-accent-foreground"
              )}
            >
              <item.icon className="size-4" />
              {item.label}
            </Link>
          );
        })}
      </nav>

      <Separator />

      {/* User */}
      <div className="flex shrink-0 items-center gap-2 p-3 pb-[max(env(safe-area-inset-bottom),0.5rem)]">
        <Avatar className="size-8">
          <AvatarFallback className="text-xs">{initials}</AvatarFallback>
        </Avatar>
        <div className="flex-1 truncate">
          <p className="truncate text-sm font-medium">{user?.name}</p>
          <p className="truncate text-xs text-muted-foreground">
            {user?.email}
          </p>
        </div>
        <ThemeToggle className="size-8 shrink-0" />
        <Button
          variant="ghost"
          size="icon"
          className="size-8 shrink-0"
          onClick={async () => {
            await signOut();
            window.location.href = "/login";
          }}
          title="Sign out"
        >
          <LogOut className="size-4" />
        </Button>
      </div>
    </>
  );
}

/**
 * Top app bar for mobile (`<md`). Sticky to the top of the viewport, contains
 * the Neura wordmark and a hamburger trigger that opens the sidebar Sheet.
 *
 * Mirrors the established mobile pattern from
 * `frontend/src/components/chat/ChatWorkspace.tsx:275-289`.
 */
function MobileTopBar() {
  const [open, setOpen] = useState(false);

  return (
    <header
      className="sticky top-0 z-40 flex h-14 shrink-0 items-center gap-2 border-b border-sidebar-border bg-sidebar px-3 text-sidebar-foreground pt-safe md:hidden"
      data-mobile-topbar
    >
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Open navigation"
            data-testid="mobile-nav-trigger"
          >
            <Menu className="size-5" />
          </Button>
        </SheetTrigger>
        <SheetContent
          side="left"
          className="w-72 max-w-[85vw] bg-sidebar p-0 text-sidebar-foreground"
          aria-describedby={undefined}
        >
          <SheetTitle className="sr-only">Neura navigation</SheetTitle>
          <div className="flex h-full flex-col" data-testid="mobile-sidebar-content">
            <SidebarContent onNavigate={() => setOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>
      <NeuraWordmark />
    </header>
  );
}

/**
 * Responsive sidebar.
 *
 * - `≥md`: renders a fixed `w-56` rail on the left of the viewport.
 * - `<md`: renders a sticky top app bar with a hamburger that opens a `Sheet`
 *   containing the same nav contents.
 *
 * Both branches share `SidebarContent` so the project picker, project nav,
 * global nav, and user footer stay identical between the rail and the Sheet.
 */
export function Sidebar() {
  return (
    <>
      <MobileTopBar />
      <aside
        className="hidden h-dvh w-56 shrink-0 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground md:flex"
        data-testid="sidebar-rail"
      >
        <SidebarContent />
      </aside>
    </>
  );
}
