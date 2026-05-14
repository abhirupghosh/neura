"use client";

import { useCallback, useState } from "react";
import { Check, Copy, Sparkles } from "lucide-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";

import { SEED_FLOW_HANDOFF } from "./docs";
import { MarkdownRenderer } from "./markdown-renderer";

interface SeedHandoffDialogProps {
  children: React.ReactNode;
}

/**
 * Renders the `seed_flow_handoff.md` brief in a centered dialog with a
 * copy-to-clipboard button so a designer can hand the verbatim brief to
 * whichever LLM they prefer (Claude, GPT-4, internal agent) to generate
 * the first canonical sequence.
 */
export function SeedHandoffDialog({ children }: SeedHandoffDialogProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(SEED_FLOW_HANDOFF);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // No-op: in some browsers (e.g. permissions denied), the copy fails
      // silently. The brief is still rendered in the dialog so designers
      // can select-and-copy manually.
    }
  }, []);

  return (
    <Dialog>
      <DialogTrigger asChild>{children}</DialogTrigger>
      <DialogContent
        data-testid="sequences-seed-handoff-dialog"
        className="max-w-3xl sm:max-w-3xl"
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" />
            Seed the first sequence
          </DialogTitle>
          <DialogDescription>
            Hand this brief to an LLM to produce a structured seed for the
            QA-agent draft-reply journey. The output should be a markdown file
            with YAML rows for{" "}
            <code className="font-mono">action_sequences</code> and{" "}
            <code className="font-mono">sequence_steps</code>.
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center justify-between">
          <span className="text-xs text-muted-foreground">
            Source: <code className="font-mono">seed_flow_handoff.md</code>
          </span>
          <Button
            type="button"
            size="sm"
            variant={copied ? "default" : "outline"}
            className="gap-1.5"
            onClick={handleCopy}
            data-testid="seed-handoff-copy-button"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" />
                Copy brief
              </>
            )}
          </Button>
        </div>

        <ScrollArea className="max-h-[58vh] rounded-md border bg-muted/30 p-4">
          <MarkdownRenderer source={SEED_FLOW_HANDOFF} />
        </ScrollArea>

        <p className="text-[11px] text-muted-foreground">
          Tip: pair this brief with a read of the schema preview card on the
          Sequences index — the LLM&apos;s output should slot cleanly into the
          two tables it describes.
        </p>
      </DialogContent>
    </Dialog>
  );
}
