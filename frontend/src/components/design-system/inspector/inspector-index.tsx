/**
 * Two-column index on desktop: searchable list (left) + empty-state CTA
 * (right). Below Tailwind's `lg` (1024px) the rail collapses and we
 * render the list directly stacked, full-width — picking a row jumps to
 * the detail route which has its own mobile tab layout.
 */
"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { ArrowLeft, MousePointerClick } from "lucide-react";

import { InspectorResourceHost } from "@/components/design-system/workbench/inspector-resource-host";
import { ComponentList } from "./component-list";
import { InspectorToastProvider } from "./toast";

export function InspectorIndex() {
  return (
    <Suspense fallback={<InspectorIndexFallback />}>
      <InspectorIndexInner />
    </Suspense>
  );
}

function InspectorIndexInner() {
  const searchParams = useSearchParams();
  const initialSearch = searchParams?.get("q") ?? "";

  return (
    <InspectorToastProvider>
      {/* NEURA-543: render the per-resource strip at the very top so a
          designer who closed the last detail view still sees their
          previously-open tabs and can re-activate them. Hidden when
          no tabs are open (hideWhenEmpty default) and no picker is
          requested. */}
      <div className="-m-8 flex h-[calc(100vh-3.5rem)] flex-col">
      <InspectorResourceHost />
      {/* Desktop: 2-col grid. Phone/tablet (<lg): single column stacked. */}
      <div className="flex h-full min-h-0 flex-col lg:grid lg:grid-cols-[minmax(280px,360px)_1fr]">
        <aside className="hidden h-full min-h-0 border-r lg:flex">
          <div className="flex size-full flex-col p-4">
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

        {/* Mobile/tablet (<lg): inline list takes the full surface. */}
        <div
          data-testid="inspector-index-mobile-list"
          className="flex min-h-0 flex-1 flex-col px-4 pt-4 pb-6 lg:hidden"
        >
          <header className="mb-3 flex items-baseline justify-between gap-2">
            <h1 className="text-lg font-semibold tracking-tight">
              Components
            </h1>
            <p className="text-[11px] text-muted-foreground">
              Tap a row to inspect.
            </p>
          </header>
          <div className="min-h-0 flex-1">
            <ComponentList
              initialSearch={initialSearch}
              syncSearchToUrl
              compact
            />
          </div>
        </div>

        <main className="hidden h-full flex-col items-center justify-center px-8 lg:flex">
          <div className="flex max-w-md flex-col items-center gap-4 text-center">
            <div className="rounded-full bg-primary/10 p-4 ring-1 ring-primary/20">
              <MousePointerClick className="size-6 text-primary" />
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
              <ArrowLeft className="size-3.5" />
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
      </div>
    </InspectorToastProvider>
  );
}

function InspectorIndexFallback() {
  return (
    <div className="-m-8 flex h-[calc(100vh-3.5rem)] items-center justify-center text-sm text-muted-foreground">
      Loading inspector…
    </div>
  );
}
