"use client";

import { useMemo, useState } from "react";
import { Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { Artifact } from "@/lib/types";
import { ArtifactPicker } from "./ArtifactPicker";
import { MicButton } from "./MicButton";
import { IntelligencePicker, type ReasoningEffort } from "./IntelligencePicker";
import { VoiceModePlaceholder } from "./VoiceModePlaceholder";

const SLASH_COMMANDS = [
  { command: "/profile", label: "/profile {name}" },
  { command: "/trace", label: "/trace {artifact}" },
  { command: "/decide", label: "/decide {question}" },
];

const EMPTY_SELECTED_ARTIFACTS: Artifact[] = [];

export function Composer({
  value,
  onChange,
  onSubmit,
  model,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
  projectId = null,
  selectedArtifacts = EMPTY_SELECTED_ARTIFACTS,
  onSelectedArtifactsChange,
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  model: string;
  reasoningEffort: ReasoningEffort;
  onModelChange: (model: string) => void;
  onReasoningEffortChange: (effort: ReasoningEffort) => void;
  projectId?: string | null;
  selectedArtifacts?: Artifact[];
  onSelectedArtifactsChange?: (artifacts: Artifact[]) => void;
  disabled?: boolean;
}) {
  const [activeCommandIndex, setActiveCommandIndex] = useState(0);
  const [dismissedSlashQuery, setDismissedSlashQuery] = useState<string | null>(null);
  const slashQuery = value.startsWith("/") && !value.includes(" ") ? value.toLowerCase() : "";
  const commandOptions = useMemo(
    () =>
      slashQuery && dismissedSlashQuery !== slashQuery
        ? SLASH_COMMANDS.filter((item) => item.command.startsWith(slashQuery))
        : [],
    [dismissedSlashQuery, slashQuery]
  );

  const selectedCommandIndex =
    commandOptions.length > 0 ? Math.min(activeCommandIndex, commandOptions.length - 1) : 0;

  function handleComposerChange(nextValue: string) {
    const nextSlashQuery =
      nextValue.startsWith("/") && !nextValue.includes(" ") ? nextValue.toLowerCase() : "";
    if (nextSlashQuery !== slashQuery) {
      setActiveCommandIndex(0);
      setDismissedSlashQuery(null);
    }
    onChange(nextValue);
  }

  function selectCommand(command: string) {
    onChange(`${command} `);
    setActiveCommandIndex(0);
    setDismissedSlashQuery(null);
  }

  return (
    <div
      data-testid="chat-composer"
      className="relative rounded-[28px] border bg-card px-3 py-2 shadow-sm"
    >
      <Textarea
        value={value}
        onChange={(event) => handleComposerChange(event.target.value)}
        onKeyDown={(event) => {
          if (commandOptions.length && event.key === "ArrowDown") {
            event.preventDefault();
            setActiveCommandIndex((current) => (current + 1) % commandOptions.length);
            return;
          }
          if (commandOptions.length && event.key === "ArrowUp") {
            event.preventDefault();
            setActiveCommandIndex(
              (current) => (current - 1 + commandOptions.length) % commandOptions.length
            );
            return;
          }
          if (commandOptions.length && event.key === "Escape") {
            event.preventDefault();
            setDismissedSlashQuery(slashQuery);
            setActiveCommandIndex(0);
            return;
          }
          if (commandOptions.length && event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            selectCommand(
              commandOptions[selectedCommandIndex]?.command || commandOptions[0].command
            );
            return;
          }
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            onSubmit();
          }
        }}
        aria-label="Message composer"
        placeholder="Message Neura"
        rows={1}
        // `dark:bg-transparent` is required: the base Textarea sets
        // `dark:bg-input/30`, and that dark: variant wins over the unprefixed
        // `bg-transparent` in dark mode — leaving a filled, rounded-md inner box
        // nested inside the composer card. Force it transparent in both themes.
        className="max-h-[40dvh] min-h-11 resize-none overflow-y-auto border-0 bg-transparent dark:bg-transparent px-1 py-2 text-[16px] text-foreground shadow-none placeholder:text-muted-foreground focus-visible:ring-0 md:text-sm"
      />
      {commandOptions.length > 0 && (
        <div className="absolute bottom-full left-3 z-20 mb-2 w-72 rounded-md border bg-popover p-1 text-sm shadow-lg">
          {commandOptions.map((item, index) => (
            <button
              key={item.command}
              type="button"
              role="option"
              aria-selected={index === selectedCommandIndex}
              className={
                index === selectedCommandIndex
                  ? "flex w-full items-center rounded px-2 py-1.5 text-left bg-muted text-foreground"
                  : "flex w-full items-center rounded px-2 py-1.5 text-left text-muted-foreground hover:bg-muted hover:text-foreground"
              }
              onMouseEnter={() => setActiveCommandIndex(index)}
              onClick={() => selectCommand(item.command)}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-1">
          <ArtifactPicker
            projectId={projectId}
            selected={selectedArtifacts}
            onChange={onSelectedArtifactsChange || (() => undefined)}
            disabled={disabled}
          />
          <IntelligencePicker
            model={model}
            reasoningEffort={reasoningEffort}
            onModelChange={onModelChange}
            onReasoningEffortChange={onReasoningEffortChange}
          />
        </div>
        <div className="flex shrink-0 items-center gap-2 md:gap-1">
          <MicButton onText={(text) => onChange(value ? `${value} ${text}` : text)} />
          <VoiceModePlaceholder />
          <Button
            type="button"
            size="icon"
            className="size-9 md:size-8"
            disabled={disabled || !value.trim()}
            onClick={onSubmit}
            aria-label="Send message"
          >
            <Send className="size-4" />
          </Button>
        </div>
      </div>
    </div>
  );
}
