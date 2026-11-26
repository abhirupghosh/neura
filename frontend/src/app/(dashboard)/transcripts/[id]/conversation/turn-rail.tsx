"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { TelemetrySessionTurn } from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import {
  MIN_RAIL_TURNS,
  humanTurnIndexAtSeq,
  minimapTickScale,
  minimapTickTopPercent,
} from "./turn-rail-logic";

/**
 * One tick per human turn, over the conversation log.
 *
 * Hidden below two turns. The tick for the turn in view stays brighter until
 * the next turn's seq. Hover stretches the tick under the pointer and the
 * two neighbours. Wheel events are handed to the conversation list.
 */
export function TurnRail({
  turns,
  visibleSeq,
  onSelect,
  onWheel,
}: {
  turns: readonly TelemetrySessionTurn[];
  visibleSeq: number | null;
  onSelect: (seq: number) => void;
  onWheel: (event: WheelEvent) => void;
}) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = rootRef.current;
    if (!node) return;
    const handler = (event: WheelEvent) => {
      event.preventDefault();
      onWheel(event);
    };
    node.addEventListener("wheel", handler, { passive: false });
    return () => node.removeEventListener("wheel", handler);
  }, [onWheel, turns.length]);

  if (turns.length < MIN_RAIL_TURNS) return null;

  const currentIndex = humanTurnIndexAtSeq(turns, visibleSeq);
  const previous = currentIndex !== null && currentIndex > 0 ? turns[currentIndex - 1] : null;
  const next =
    currentIndex === null
      ? turns[0]
      : currentIndex < turns.length - 1
        ? turns[currentIndex + 1]
        : null;
  const active = activeIndex !== null ? turns[activeIndex] : null;

  return (
    <div
      ref={rootRef}
      data-testid="timeline-minimap"
      className="pointer-events-auto absolute inset-y-0 left-0 z-20 flex w-14 flex-col items-center py-1"
    >
      <Button
        type="button"
        variant="ghost"
        size="icon-xs"
        aria-label="Previous turn"
        disabled={previous === null}
        onClick={() => {
          if (previous) onSelect(previous.seq);
        }}
      >
        <ChevronUp aria-hidden className="size-3.5" />
      </Button>
      <div
        className="relative min-h-0 w-full flex-1"
        onMouseLeave={() => setActiveIndex(null)}
      >
        {turns.map((turn, index) => {
          const distance = activeIndex === null ? null : Math.abs(index - activeIndex);
          const scale = minimapTickScale(distance);
          const current = index === currentIndex;
          const name = turn.text ? `Jump to turn: ${turn.text}` : "Jump to turn";
          return (
            <button
              key={turn.seq}
              type="button"
              aria-label={name}
              data-seq={turn.seq}
              data-current={current ? "true" : "false"}
              data-scale={scale.toFixed(3)}
              className="absolute top-var left-1 flex h-4 w-10 -translate-y-1/2 items-center bg-transparent p-0"
              style={
                {
                  "--offset": `${minimapTickTopPercent(index, turns.length)}%`,
                } as CSSProperties
              }
              onMouseEnter={() => setActiveIndex(index)}
              onFocus={() => setActiveIndex(index)}
              onBlur={() => setActiveIndex((value) => (value === index ? null : value))}
              onClick={() => onSelect(turn.seq)}
            >
              <span
                aria-hidden
                className={cn(
                  "pointer-events-none h-0.5 w-6 origin-left shift-var rounded-full",
                  current ? "bg-foreground/80" : "bg-muted-foreground/35",
                )}
                style={{ "--shift": `scaleX(${scale})` } as CSSProperties}
              />
            </button>
          );
        })}
        {active ? (
          <div
            aria-hidden
            className="pointer-events-none absolute top-var left-10 z-30 w-72 -translate-y-1/2 rounded-md border border-border bg-popover p-3 text-popover-foreground shadow-md"
            style={
              {
                "--offset": `${minimapTickTopPercent(activeIndex ?? 0, turns.length)}%`,
              } as CSSProperties
            }
            data-testid="timeline-minimap-preview"
          >
            <p className="truncate text-sm font-medium">{active.text || "Turn"}</p>
            {active.assistant_text ? (
              <p className="mt-1 line-clamp-3 text-sm leading-5 text-muted-foreground">
                {active.assistant_text}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>
      <Button
        type="button"
        variant="ghost"
        size="icon-xs"
        aria-label="Next turn"
        disabled={next === null}
        onClick={() => {
          if (next) onSelect(next.seq);
        }}
      >
        <ChevronDown aria-hidden className="size-3.5" />
      </Button>
    </div>
  );
}
