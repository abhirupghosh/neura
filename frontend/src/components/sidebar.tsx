"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useParams } from "next/navigation";
import {
  Bot,
  Brain,
  BookOpen,
  CalendarDays,
  CircleDot,
  FolderGit2,
  Kanban,
  LayoutDashboard,
  ListChecks,
  ListTodo,
  LogOut,
  Menu,
  MessageSquare,
  MessageSquareText,
  Palette,
  Settings,
  Terminal,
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

const PROJECT_NAV_ITEMS = [
  { href: "board", label: "Board", icon: LayoutDashboard },
  { href: "issues", label: "Issues", icon: CircleDot },
  { href: "tasks", label: "Tasks", icon: ListTodo },
  { href: "sessions", label: "Sessions", icon: Terminal },
  { href: "chat", label: "Chat", icon: MessageSquare },
  { href: "library", label: "Library", icon: BookOpen },
  { href: "memories", label: "Memories", icon: Brain },
];

const GLOBAL_NAV_ITEMS = [
  { href: "/chat", label: "Personal Chat", icon: MessageSquare },
  { href: "/todos", label: "To-dos", icon: ListChecks },
  { href: "/board", label: "Boards", icon: Kanban },
  { href: "/repos", label: "Repositories", icon: FolderGit2 },
  { href: "/meetings/phase3-identity-resolver", label: "Meetings", icon: CalendarDays },
  { href: "/transcripts", label: "Transcripts", icon: MessageSquareText },
  { href: "/automations", label: "Automations", icon: Bot },
  { href: "/library", label: "Library", icon: BookOpen },
  { href: "/design-system", label: "Design System", icon: Palette },
  { href: "/settings", label: "Global Settings", icon: Settings },
];

function NeuraWordmark() {
  return (
    <div className="flex items-center gap-2">
      <div className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground text-sm font-bold">
        N
      </div>
      <span className="text-lg font-semibold">Neura</span>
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
  const params = useParams();
  const { data: session } = useSession();
  const user = session?.user;

  const projectId = params.projectId as string | undefined;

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

      {/* Project-scoped Nav */}
      <nav className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 py-3">
        <p className="px-3 pb-1 text-xs font-semibold uppercase tracking-wider text-sidebar-foreground/50">
          Project
        </p>
        {PROJECT_NAV_ITEMS.map((item) => {
          const href = projectId
            ? `/projects/${projectId}/${item.href}`
            : "#";
          const isActive =
            projectId &&
            (pathname === href || pathname.startsWith(href + "/"));
          const isDisabled = !projectId;

          if (isDisabled) {
            return (
              <span
                key={item.href}
                className="flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium text-sidebar-foreground/30 cursor-not-allowed"
              >
                <item.icon className="size-4" />
                {item.label}
              </span>
            );
          }

          return (
            <Link
              key={item.href}
              href={href}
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

        <Separator className="my-2" />

        <p className="px-3 pb-1 text-xs font-semibold uppercase tracking-wider text-sidebar-foreground/50">
          Global
        </p>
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
        className="hidden h-dvh w-56 shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground md:flex"
        data-testid="sidebar-rail"
      >
        <SidebarContent />
      </aside>
    </>
  );
}
