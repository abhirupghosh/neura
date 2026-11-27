"use client";

import { useMemo, useState } from "react";
import { Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { Artifact } from "@/lib/types";
import { ArtifactPicker } from "./ArtifactPicker";
import { MicButton } from "./MicButton";
import { IntelligencePicker, type ReasoningEffort } from "./IntelligencePicker";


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
      className="relative mb-4 rounded-28px border border-foreground/70 bg-card px-3 py-2 shadow-sm"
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
        variant="unstyled"
        // Base padding is px-2.5; -mx-1.5 keeps the text inset at px-1 inside
        // the composer card without restyling the field.
        className="max-h-[40dvh] min-h-11 -mx-1.5 resize-none overflow-y-auto"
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
      <div className="flex flex-wrap items-center gap-2">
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
        <MicButton onText={(text) => onChange(value ? `${value} ${text}` : text)} />
        <Button
          type="button"
          variant="send"
          size="icon"
          className="size-11"
          disabled={disabled || !value.trim()}
          onClick={onSubmit}
          aria-label="Send message"
        >
          <Send className="size-4" />
        </Button>
      </div>
    </div>
  );
}
