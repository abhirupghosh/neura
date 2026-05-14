/**
 * Prose tab — the four agent-facing fields rendered as labelled
 * sections, each with a schema-docs.json tooltip on hover.
 */
"use client";

import { Info } from "lucide-react";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { getFieldDocs } from "@/lib/design-system/schema-docs";
import type { DSComponent } from "@/lib/design-system/types";

interface ProseTabProps {
  component: DSComponent;
}

const FIELDS: Array<{ key: keyof DSComponent; label: string }> = [
  { key: "when_used", label: "When used" },
  { key: "how_behaves", label: "How it behaves" },
  { key: "interactions", label: "Interactions" },
  { key: "information", label: "Information" },
];

export function ProseTab({ component }: ProseTabProps) {
  return (
    <TooltipProvider>
      <div className="flex flex-col gap-5">
        {FIELDS.map(({ key, label }) => {
          const value = (component[key] as string | null | undefined) ?? "";
          const fieldDoc = getFieldDocs("components", key as string);
          return (
            <section
              key={key as string}
              data-testid={`prose-section-${key as string}`}
              className="flex flex-col gap-1.5"
            >
              <header className="flex items-center gap-1.5">
                <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {label}
                </h3>
                {fieldDoc?.description ? (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        className="rounded-full p-0.5 text-muted-foreground/60 hover:text-foreground"
                        aria-label={`What is ${label}?`}
                        data-testid={`prose-tooltip-${key as string}`}
                      >
                        <Info className="h-3 w-3" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent className="max-w-[280px]">
                      <p className="text-[11px] leading-snug">
                        <span className="font-mono opacity-70">
                          components.{key as string}
                        </span>
                        <br />
                        {fieldDoc.description}
                      </p>
                    </TooltipContent>
                  </Tooltip>
                ) : null}
                <span className="ml-auto font-mono text-[10px] text-muted-foreground/60">
                  {value ? `${value.length} chars` : "empty"}
                </span>
              </header>
              <div
                className={cn(
                  "whitespace-pre-wrap rounded-md border bg-background px-3 py-2.5 text-[13px] leading-relaxed",
                  !value && "italic text-muted-foreground",
                )}
              >
                {value || "—"}
              </div>
            </section>
          );
        })}
      </div>
    </TooltipProvider>
  );
}
