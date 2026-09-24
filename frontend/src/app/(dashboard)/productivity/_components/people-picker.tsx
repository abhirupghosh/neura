"use client";

import { ChevronDown, Users } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { ProductivityPerson, UserScope } from "@/lib/api/productivity";

interface Props {
  value: UserScope;
  people: ProductivityPerson[];
  ownUserId: string | undefined;
  labelFor: (userId: string) => string;
  onChange: (next: UserScope) => void;
}

export function scopeSummary(
  value: UserScope,
  labelFor: (userId: string) => string,
): string {
  if (value.kind === "self") return "You";
  if (value.kind === "all") return "Everyone";
  if (value.ids.length === 1) return labelFor(value.ids[0]);
  return `${value.ids.length} people`;
}

/**
 * Admin-only person picker: multi-select plus "Everyone". Rendered only
 * when the capability probe says `can_view_others`; non-admins get no
 * control at all (the page shows a static "You" instead).
 */
export function PeoplePicker({ value, people, ownUserId, labelFor, onChange }: Props) {
  const selected = new Set(value.kind === "users" ? value.ids : []);
  if (value.kind === "self" && ownUserId) selected.add(ownUserId);

  const toggle = (id: string, checked: boolean) => {
    const next = new Set(value.kind === "users" ? value.ids : []);
    if (value.kind === "self" && ownUserId) next.add(ownUserId);
    if (checked) next.add(id);
    else next.delete(id);
    const ids = Array.from(next);
    if (ids.length === 0) onChange({ kind: "self" });
    else if (ids.length === 1 && ids[0] === ownUserId) onChange({ kind: "self" });
    else onChange({ kind: "users", ids });
  };

  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="shrink-0 text-xs text-muted-foreground">People</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            data-testid="people-picker"
            aria-label={`People: ${scopeSummary(value, labelFor)}`}
            className="h-9 max-w-56 justify-between gap-2 px-3 text-sm active:scale-[0.96] transition-[transform,background-color,border-color] duration-150"
          >
            <Users aria-hidden className="size-3.5 opacity-60" />
            <span className="truncate font-medium">{scopeSummary(value, labelFor)}</span>
            <ChevronDown aria-hidden className="size-3.5 opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-96 min-w-60 overflow-y-auto">
          <DropdownMenuCheckboxItem
            checked={value.kind === "all"}
            onCheckedChange={(checked: boolean) =>
              onChange(checked ? { kind: "all" } : { kind: "self" })
            }
          >
            Everyone
          </DropdownMenuCheckboxItem>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>People</DropdownMenuLabel>
          {people.map((p) => (
            <DropdownMenuCheckboxItem
              key={p.user_id}
              checked={value.kind !== "all" && selected.has(p.user_id)}
              disabled={value.kind === "all"}
              onCheckedChange={(checked: boolean) => toggle(p.user_id, checked)}
            >
              <span className="truncate">{labelFor(p.user_id)}</span>
              {p.email && labelFor(p.user_id) !== p.email ? (
                <span className="ml-2 truncate text-xs text-muted-foreground">{p.email}</span>
              ) : null}
            </DropdownMenuCheckboxItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
