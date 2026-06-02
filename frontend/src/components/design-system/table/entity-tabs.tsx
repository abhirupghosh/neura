"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

import type { EntityKind } from "./types";

const TABS: { id: EntityKind; label: string }[] = [
  { id: "components", label: "Components" },
  { id: "sections", label: "Sections" },
  { id: "screens", label: "Screens" },
  { id: "pages", label: "Pages" },
  { id: "flows", label: "Flows" },
  { id: "tokens", label: "Tokens" },
  { id: "sequences", label: "Sequences" },
];

interface Props {
  active: EntityKind;
  onChange: (kind: EntityKind) => void;
  counts: Record<EntityKind, number>;
}

export function EntityTabs({ active, onChange, counts }: Props) {
  return (
    <div
      role="tablist"
      aria-label="Entity"
      className="flex flex-wrap items-center gap-1 border-b"
      data-testid="entity-tabs"
    >
      {TABS.map((tab) => {
        const isActive = active === tab.id;
        return (
          <button type="button"
            key={tab.id}
            role="tab"
            aria-selected={isActive}
            aria-controls={`panel-${tab.id}`}
            onClick={() => onChange(tab.id)}
            className={cn(
              "relative inline-flex items-center gap-2 px-3 py-2 text-sm transition-colors",
              isActive
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground"
            )}
            data-testid={`entity-tab-${tab.id}`}
          >
            <span>{tab.label}</span>
            <span
              className={cn(
                "rounded-full px-1.5 py-0.5 text-[10px] font-medium",
                isActive
                  ? "bg-foreground/10 text-foreground"
                  : "bg-muted text-muted-foreground"
              )}
              data-testid={`entity-tab-count-${tab.id}`}
            >
              {counts[tab.id]}
            </span>
            {isActive ? (
              <span
                aria-hidden
                className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-foreground"
              />
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
