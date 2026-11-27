import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  actions,
  nav,
  className,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  /** Section links that belong to this title, drawn under it on the same rule. */
  nav?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("border-b border-border", nav ? "pb-0" : "pb-5", className)}>
      <div className={cn("flex flex-wrap items-center justify-between gap-x-6 gap-y-3", nav && "pb-3")}>
        <div className="min-w-0 space-y-1">
          <h1 className="font-heading text-h3 text-foreground">{title}</h1>
          {description ? (
            <p className="max-w-2xl text-pretty text-body-sm text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>
        ) : null}
      </div>
      {nav ? <div className="min-w-0">{nav}</div> : null}
    </header>
  );
}
