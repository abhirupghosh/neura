import * as React from "react";
import type { LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

/**
 * The single empty-state language for the app (see frontend/DESIGN.md).
 * One quiet headline, one muted sentence, and at most one action.
 * Card is a hairline panel, left aligned, so the copy sits on the same
 * edge as the other rows in that panel. Bare is the same stack with no box.
 */
export interface EmptyStateProps
  extends Omit<React.ComponentProps<"div">, "title"> {
  icon?: LucideIcon;
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Primary call to action (e.g. a <Button>). Keep it to one. */
  action?: React.ReactNode;
  /** `card` (default) draws a hairline surface; `bare` omits it. `contrast` uses a darker outline on a gray page. */
  variant?: "card" | "bare" | "contrast";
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
        "flex flex-col items-start gap-3 px-5 py-8 text-left",
        variant === "card" && "rounded-lg border border-foreground/70 bg-card",
        variant === "contrast" && "rounded-lg border border-foreground/70 bg-card",
        variant === "bare" && "px-0",
        className,
      )}
      {...props}
    >
      {Icon && (
        <div className="flex size-9 items-center justify-center rounded-full border border-foreground/70 bg-background text-foreground">
          <Icon className="size-4" />
        </div>
      )}
      <div className="space-y-1">
        <h3 className="text-balance font-heading text-h5 text-foreground">
          {title}
        </h3>
        {description && (
          <p className="max-w-md text-body-sm text-pretty text-muted-foreground">
            {description}
          </p>
        )}
      </div>
      {action && <div className="mt-1">{action}</div>}
    </div>
  );
}
