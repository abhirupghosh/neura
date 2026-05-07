"use client";

import { Mic } from "lucide-react";
import { Button } from "@/components/ui/button";

type SpeechRecognitionResultLike = {
  0?: { transcript?: string };
};

type SpeechRecognitionEventLike = {
  results: Iterable<SpeechRecognitionResultLike>;
};

type SpeechRecognitionLike = {
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  start: () => void;
};

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

export function MicButton({ onText }: { onText?: (text: string) => void }) {
  function start() {
    const Ctor =
      (window as unknown as { SpeechRecognition?: SpeechRecognitionConstructor })
        .SpeechRecognition ||
      (window as unknown as { webkitSpeechRecognition?: SpeechRecognitionConstructor })
        .webkitSpeechRecognition;
    if (!Ctor) return;
    const recognition = new Ctor();
    recognition.onresult = (event) => {
      const text = Array.from(event.results)
        .map((result) => result[0]?.transcript || "")
        .join(" ");
      onText?.(text);
    };
    recognition.start();
  }

  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="h-8 w-8 shrink-0 md:h-8 md:w-8"
      onClick={start}
      aria-label="Dictate message"
    >
      <Mic className="h-4 w-4" />
    </Button>
  );
}
