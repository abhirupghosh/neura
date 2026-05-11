"use client";

import Link from "next/link";
import { usePathname, useParams } from "next/navigation";
import {
  Brain,
  BookOpen,
  CalendarDays,
  CircleDot,
  LayoutDashboard,
  ListTodo,
  LogOut,
  MessageSquare,
  Settings,
  Terminal,
} from "lucide-react";
import { useSession, signOut } from "@/lib/auth/client";
import { Button } from "@/components/ui/button";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Separator } from "@/components/ui/separator";
import { ProjectPicker } from "@/components/project-picker";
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
  { href: "/meetings/phase3-identity-resolver", label: "Meetings", icon: CalendarDays },
  { href: "/library", label: "Library", icon: BookOpen },
  { href: "/settings", label: "Global Settings", icon: Settings },
];

export function Sidebar() {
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
    <aside className="flex h-screen w-56 shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground">
      {/* Logo */}
      <div className="flex h-14 items-center gap-2 px-4">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary text-primary-foreground text-sm font-bold">
          N
        </div>
        <span className="text-lg font-semibold">Neura</span>
      </div>

      <Separator />

      {/* Project Picker */}
      <div className="px-2 py-2">
        <ProjectPicker />
      </div>

      <Separator />

      {/* Project-scoped Nav */}
      <nav className="flex-1 space-y-1 px-2 py-3">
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
                <item.icon className="h-4 w-4" />
                {item.label}
              </span>
            );
          }

          return (
            <Link
              key={item.href}
              href={href}
              className={cn(
                "flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors",
                isActive
                  ? "bg-sidebar-accent text-sidebar-accent-foreground"
                  : "text-sidebar-foreground/70 hover:bg-sidebar-accent/50 hover:text-sidebar-accent-foreground"
              )}
            >
              <item.icon className="h-4 w-4" />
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
              className={cn(
                "flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors",
                isActive
                  ? "bg-sidebar-accent text-sidebar-accent-foreground"
                  : "text-sidebar-foreground/70 hover:bg-sidebar-accent/50 hover:text-sidebar-accent-foreground"
              )}
            >
              <item.icon className="h-4 w-4" />
              {item.label}
            </Link>
          );
        })}
      </nav>

      <Separator />

      {/* User */}
      <div className="flex items-center gap-2 px-3 py-3">
        <Avatar className="h-8 w-8">
          <AvatarFallback className="text-xs">{initials}</AvatarFallback>
        </Avatar>
        <div className="flex-1 truncate">
          <p className="truncate text-sm font-medium">{user?.name}</p>
          <p className="truncate text-xs text-muted-foreground">
            {user?.email}
          </p>
        </div>
        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8 shrink-0"
          onClick={async () => {
            await signOut();
            window.location.href = "/login";
          }}
          title="Sign out"
        >
          <LogOut className="h-4 w-4" />
        </Button>
      </div>
    </aside>
  );
}
