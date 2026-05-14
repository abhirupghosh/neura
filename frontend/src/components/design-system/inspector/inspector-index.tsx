/**
 * Two-column index: searchable list (left) + empty-state CTA (right).
 * The right pane invites the designer to pick a component; the list
 * itself is keyboard-navigable so the cursor never leaves the list.
 */
"use client";

import { useSearchParams } from "next/navigation";
import { ArrowLeft, MousePointerClick } from "lucide-react";

import { ComponentList } from "./component-list";
import { InspectorToastProvider } from "./toast";

export function InspectorIndex() {
  const searchParams = useSearchParams();
  const initialSearch = searchParams?.get("q") ?? "";

  return (
    <InspectorToastProvider>
      <div className="-m-8 grid h-[calc(100vh-3.5rem)] grid-cols-1 lg:grid-cols-[minmax(280px,360px)_1fr]">
        <aside className="hidden h-full min-h-0 border-r lg:flex">
          <div className="flex h-full w-full flex-col p-4">
            <header className="mb-2 flex items-center justify-between">
              <div>
                <h2 className="text-sm font-semibold tracking-tight">
                  Components
                </h2>
                <p className="text-[11px] text-muted-foreground">
                  Pick one to inspect every prose field, prototype, and
                  revision.
                </p>
              </div>
            </header>
            <div className="min-h-0 flex-1">
              <ComponentList
                initialSearch={initialSearch}
                syncSearchToUrl
              />
            </div>
          </div>
        </aside>

        {/* Mobile-only inline list (rail collapses on narrow viewports). */}
        <div className="block px-4 pt-4 lg:hidden">
          <ComponentList
            initialSearch={initialSearch}
            syncSearchToUrl
            compact
          />
        </div>

        <main className="hidden h-full flex-col items-center justify-center px-8 lg:flex">
          <div className="flex max-w-md flex-col items-center gap-4 text-center">
            <div className="rounded-full bg-primary/10 p-4 ring-1 ring-primary/20">
              <MousePointerClick className="h-6 w-6 text-primary" />
            </div>
            <div className="flex flex-col gap-1.5">
              <h1 className="text-xl font-semibold tracking-tight">
                Inspector
              </h1>
              <p className="text-sm text-muted-foreground">
                Pick a component from the list to see its canonical
                prototype, Storybook live view, prose fields, tokens,
                relationships, revisions, and every attached prototype
                in one screen.
              </p>
            </div>
            <div className="flex items-center gap-2 text-[12px] text-muted-foreground">
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>Start with the list on the left.</span>
            </div>
            <ul className="mt-2 grid w-full grid-cols-2 gap-2 text-left">
              <li className="rounded-md border bg-card p-3">
                <p className="font-mono text-[11px] uppercase text-muted-foreground">
                  ↑ ↓
                </p>
                <p className="text-[12px]">Move selection</p>
              </li>
              <li className="rounded-md border bg-card p-3">
                <p className="font-mono text-[11px] uppercase text-muted-foreground">
                  j / k
                </p>
                <p className="text-[12px]">Vim-style nav</p>
              </li>
              <li className="rounded-md border bg-card p-3">
                <p className="font-mono text-[11px] uppercase text-muted-foreground">
                  enter
                </p>
                <p className="text-[12px]">Open component</p>
              </li>
              <li className="rounded-md border bg-card p-3">
                <p className="font-mono text-[11px] uppercase text-muted-foreground">
                  /
                </p>
                <p className="text-[12px]">Focus search</p>
              </li>
            </ul>
          </div>
        </main>
      </div>
    </InspectorToastProvider>
  );
}
