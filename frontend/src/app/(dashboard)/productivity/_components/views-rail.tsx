"use client";

import { X } from "lucide-react";

import type { TrendsView } from "@/lib/productivity-filters";
import { cn } from "@/lib/utils";

interface Props {
  defaults: readonly TrendsView[];
  saved: TrendsView[];
  activeId: string | undefined;
  onLoad: (view: TrendsView) => void;
  onDelete: (id: string) => void;
}

/** Default + saved Trends views. Horizontal chips on mobile, a rail on desktop. */
export function ViewsRail({ defaults, saved, activeId, onLoad, onDelete }: Props) {
  return (
    <nav aria-label="Trends views" className="flex min-w-0 flex-col gap-3 self-start rounded-2xl border bg-card/40 p-2">
      <ViewGroup title="Views">
        {defaults.map((v) => (
          <ViewButton key={v.id} view={v} active={v.id === activeId} onLoad={onLoad} />
        ))}
      </ViewGroup>
      {saved.length > 0 ? (
        <ViewGroup title="Saved">
          {saved.map((v) => (
            <li key={v.id} className="group relative shrink-0 lg:shrink">
              <ViewButton view={v} active={v.id === activeId} onLoad={onLoad} bare />
              <button
                type="button"
                onClick={() => onDelete(v.id)}
                aria-label={`Delete view ${v.name}`}
                className="absolute right-1 top-1.5 inline-flex size-6 items-center justify-center rounded text-muted-foreground opacity-100 transition-opacity duration-150 hover:text-foreground lg:opacity-0 lg:group-hover:opacity-100 lg:focus-visible:opacity-100"
              >
                <X aria-hidden className="size-3.5" />
              </button>
            </li>
          ))}
        </ViewGroup>
      ) : null}
    </nav>
  );
}

function ViewGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="px-2 pb-1 pt-1 text-xs uppercase tracking-wide text-muted-foreground">{title}</h3>
      <ul className="flex gap-1 overflow-x-auto lg:flex-col lg:overflow-visible">{children}</ul>
    </div>
  );
}

function ViewButton({
  view,
  active,
  onLoad,
  bare = false,
}: {
  view: TrendsView;
  active: boolean;
  onLoad: (v: TrendsView) => void;
  bare?: boolean;
}) {
  const button = (
    <button
      type="button"
      onClick={() => onLoad(view)}
      aria-pressed={active}
      className={cn(
        "block w-full rounded-md px-2 py-1.5 pr-7 text-left text-sm whitespace-nowrap lg:whitespace-normal",
        "active:scale-[0.96] transition-[transform,background-color,color] duration-150",
        active ? "bg-muted text-foreground" : "text-foreground/80 hover:bg-muted/50 hover:text-foreground",
      )}
    >
      <span className="block truncate">{view.name}</span>
    </button>
  );
  return bare ? button : <li className="shrink-0 lg:shrink">{button}</li>;
}
