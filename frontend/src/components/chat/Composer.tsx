"use client";

import { Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { Artifact } from "@/lib/types";
import { ArtifactPicker } from "./ArtifactPicker";
import { MicButton } from "./MicButton";
import { ModelReasoningPicker, type ReasoningEffort } from "./ModelReasoningPicker";
import { VoiceModePlaceholder } from "./VoiceModePlaceholder";

export function Composer({
  value,
  onChange,
  onSubmit,
  model,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
  projectId = null,
  selectedArtifacts = [],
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
  return (
    <div className="rounded-[28px] border border-[#d6ddd4] bg-white px-3 py-2 shadow-sm">
      <Textarea
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            onSubmit();
          }
        }}
        aria-label="Message composer"
        placeholder="Message Neura"
        className="min-h-11 resize-none border-0 bg-transparent px-1 py-2 text-[16px] text-[#202420] shadow-none placeholder:text-[#7a847b] focus-visible:ring-0"
      />
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <ArtifactPicker
            projectId={projectId}
            selected={selectedArtifacts}
            onChange={onSelectedArtifactsChange || (() => undefined)}
            disabled={disabled}
          />
          <ModelReasoningPicker
            model={model}
            reasoningEffort={reasoningEffort}
            onModelChange={onModelChange}
            onReasoningEffortChange={onReasoningEffortChange}
          />
        </div>
        <div className="flex items-center gap-1">
          <MicButton onText={(text) => onChange(value ? `${value} ${text}` : text)} />
          <VoiceModePlaceholder />
          <Button
            type="button"
            size="icon"
            className="h-8 w-8 bg-[#1f3d33] text-white hover:bg-[#183027] disabled:bg-[#cbd3ca]"
            disabled={disabled || !value.trim()}
            onClick={onSubmit}
            aria-label="Send message"
          >
            <Send className="h-4 w-4" />
          </Button>
        </div>
      </div>
    </div>
  );
}
