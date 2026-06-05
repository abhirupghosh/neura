import * as React from "react";
import type { LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

/**
 * The single empty-state language for the app (see frontend/DESIGN.md). The
 * audit found three competing styles — carded+iconic (Sessions), bare centered
 * text (Issues "No issues found"), and uncarded free-floating (Workspaces).
 * This replaces all of them: an editorial serif headline, a muted one-line
 * body, and an optional single action, in a dashed-border card.
 */
export interface EmptyStateProps
  extends Omit<React.ComponentProps<"div">, "title"> {
  icon?: LucideIcon;
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Primary call to action (e.g. a <Button>). Keep it to one. */
  action?: React.ReactNode;
  /** `card` (default) draws a dashed bordered surface; `bare` omits it. */
  variant?: "card" | "bare";
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  variant = "card",
  className,
  ...props
}: EmptyStateProps) {
  return (
    <div
      data-slot="empty-state"
      className={cn(
        "flex flex-col items-center justify-center gap-3 px-6 py-12 text-center",
        variant === "card" &&
          "rounded-lg border border-dashed border-border bg-card/40",
        className,
      )}
      {...props}
    >
      {Icon && (
        <div className="flex size-11 items-center justify-center rounded-full bg-muted text-muted-foreground">
          <Icon className="size-5" />
        </div>
      )}
      <div className="space-y-1">
        <h3 className="font-serif text-lg font-medium text-foreground text-balance">
          {title}
        </h3>
        {description && (
          <p className="mx-auto max-w-sm text-sm text-muted-foreground text-pretty">
            {description}
          </p>
        )}
      </div>
      {action && <div className="mt-1">{action}</div>}
    </div>
  );
}
