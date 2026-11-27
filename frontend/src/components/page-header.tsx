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
    <header className={cn("border-b border-border", nav ? "pb-0" : "pb-4", className)}>
      <div className={cn("flex flex-wrap items-start justify-between gap-x-6 gap-y-3", nav && "pb-3")}>
        <div className="min-w-0 flex-1 basis-full space-y-1 sm:basis-auto">
          <h1 className="font-heading text-h3 text-balance text-foreground">{title}</h1>
          {description ? (
            <p className="max-w-xl text-pretty text-body-sm text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div className="flex w-full min-w-0 flex-wrap items-center gap-2 sm:w-auto sm:shrink-0">{actions}</div>
        ) : null}
      </div>
      {nav ? <div className="min-w-0">{nav}</div> : null}
    </header>
  );
}
