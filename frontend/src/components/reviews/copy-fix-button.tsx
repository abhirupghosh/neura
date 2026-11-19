"use client";

import { Copy } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { copyText } from "@/lib/reviews/fix-prompt";

import { Keycap } from "./review-glyphs";

/**
 * Copies a fix prompt for the user's coding agent. `prompt` may be a function
 * returning a promise (the inbox fetches findings on click).
 */
export function CopyFixButton({
  prompt,
  label = "Copy fix",
  count,
  shortcut,
  variant = "outline",
  size = "xs",
  testId,
}: {
  prompt: string | (() => Promise<string>);
  label?: string;
  count?: number;
  shortcut?: string;
  variant?: "outline" | "default" | "ghost" | "secondary";
  size?: "xs" | "sm";
  testId?: string;
}) {
  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      data-testid={testId}
      onClick={(e) => {
        e.stopPropagation();
        void copyFixPrompt(typeof prompt === "string" ? prompt : prompt());
      }}
    >
      <Copy aria-hidden />
      {label}
      {count != null ? <span className="tabular-nums">({count})</span> : null}
      {shortcut ? <Keycap className="ml-1">{shortcut}</Keycap> : null}
    </Button>
  );
}

export async function copyFixPrompt(text: string | Promise<string>): Promise<boolean> {
  const ok = await copyText(text);
  if (ok) toast.success("Fix prompt copied. Paste it into your coding agent.");
  else toast.error("Nothing to copy, or the clipboard is blocked.");
  return ok;
}
