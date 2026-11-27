import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  actions,
  nav,
  className,
  descriptionClassName,
  stackActions = false,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  /** Section links that belong to this title, drawn under it on the same rule. */
  nav?: ReactNode;
  className?: string;
  /** Extra classes on the description. Use this to darken one page's subtitle. */
  descriptionClassName?: string;
  /**
   * Phone: description sits under the title, and the actions span the content
   * width beneath it. From `sm` up, the actions stay on the title row.
   */
  stackActions?: boolean;
}) {
  const heading = (
    <h1 className="font-heading text-h3 text-balance text-foreground">{title}</h1>
  );
  const descriptionNode = description ? (
    <p className={cn("max-w-xl text-pretty text-body-sm text-muted-foreground", descriptionClassName)}>
      {description}
    </p>
  ) : null;

  return (
    <header className={cn("border-b border-foreground/70", nav ? "pb-0" : "pb-4", className)}>
      <div className={cn("flex items-start justify-between gap-x-4 gap-y-2", nav && "pb-3")}>
        {stackActions ? (
          <div className="grid min-w-0 flex-1 grid-cols-1 items-start gap-x-3 gap-y-1 sm:grid-cols-[minmax(0,1fr)_auto]">
            <div className="sm:col-start-1 sm:row-start-1">{heading}</div>
            {descriptionNode ? (
              <div className="order-2 sm:order-none sm:col-span-2 sm:row-start-2">{descriptionNode}</div>
            ) : null}
            {actions ? (
              <div className="order-3 mt-2 flex w-full flex-col items-start gap-2 sm:order-none sm:col-start-2 sm:row-start-1 sm:mt-0 sm:w-auto sm:max-w-full sm:flex-row sm:flex-wrap sm:items-center sm:justify-end">
                {actions}
              </div>
            ) : null}
          </div>
        ) : (
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
              {heading}
              {actions ? (
                <div className="flex min-w-0 max-w-full flex-wrap items-center justify-end gap-2">{actions}</div>
              ) : null}
            </div>
            {descriptionNode}
          </div>
        )}
      </div>
      {nav ? <div className="min-w-0">{nav}</div> : null}
    </header>
  );
}
