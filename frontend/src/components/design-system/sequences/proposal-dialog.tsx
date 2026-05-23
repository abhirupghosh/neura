"use client";

import { BookOpen, ExternalLink } from "lucide-react";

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

import { ACTION_SEQUENCES_EXPLAINER } from "./docs";
import { MarkdownRenderer } from "./markdown-renderer";

interface ProposalDialogProps {
  children: React.ReactNode;
}

/**
 * Renders the `action_sequences_explainer.md` proposal in a centered dialog.
 * The trigger is whatever the caller passes via `children` (typically a card
 * on the empty-state hero). Content is scrollable and visually quoted to
 * communicate "this is a doc we're showing you" rather than "this is UI you
 * can act on yet."
 */
export function ProposalDialog({ children }: ProposalDialogProps) {
  return (
    <Dialog>
      <DialogTrigger asChild>{children}</DialogTrigger>
      <DialogContent
        data-testid="sequences-proposal-dialog"
        className="max-w-3xl sm:max-w-3xl"
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <BookOpen className="h-4 w-4 text-primary" />
            Action sequences — proposal
          </DialogTitle>
          <DialogDescription>
            The original brief that motivated the{" "}
            <code className="font-mono">action_sequences</code> and{" "}
            <code className="font-mono">sequence_steps</code> tables.
          </DialogDescription>
        </DialogHeader>

        <ScrollArea className="max-h-[60vh] pr-3">
          <MarkdownRenderer source={ACTION_SEQUENCES_EXPLAINER} />
        </ScrollArea>

        <div className="flex items-center justify-between border-t pt-3 text-xs text-muted-foreground">
          <span>
            Source:{" "}
            <code className="font-mono">action_sequences_explainer.md</code>
          </span>
          <Button asChild size="sm" variant="ghost" className="gap-1.5">
            <a
              href="https://linear.app/platform/document/qa-agent-flows-and-screens-88b105840a7d"
              target="_blank"
              rel="noreferrer noopener"
            >
              QA Agent flows doc
              <ExternalLink className="h-3 w-3" />
            </a>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
