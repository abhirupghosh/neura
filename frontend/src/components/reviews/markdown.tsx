"use client";

import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";

import { cn } from "@/lib/utils";
import { stripEmptyFencedCodeBlocks } from "@/lib/pr-patch-helpers";

/**
 * Markdown from reviews, replies and PR descriptions (untrusted text). Raw
 * HTML is dropped unless `allowHtml` is set; the PR description allows it,
 * like the PR conversation cards, because GitHub descriptions use it. Even
 * then, interactive and embedding elements are unwrapped to their text: a
 * bot's `<button>` in a description must not become a live control (and a
 * nested one breaks hydration).
 */
const DISALLOWED_HTML = ["button", "input", "select", "textarea", "form", "iframe", "object", "embed"];

export function ReviewMarkdown({
  children,
  className,
  allowHtml = false,
}: {
  children: string;
  className?: string;
  allowHtml?: boolean;
}) {
  return (
    <div
      className={cn(
        "prose prose-sm dark:prose-invert min-w-0 max-w-none break-words text-sm [&_h1]:text-base [&_h2]:text-sm [&_h3]:text-sm [&_pre]:max-w-full [&_pre]:overflow-x-hidden [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_pre]:break-all [&_pre]:whitespace-pre-wrap [&_code]:text-[12px] [&_code]:[overflow-wrap:anywhere]",
        className
      )}
    >
      <Streamdown
        plugins={{ code }}
        isAnimating={false}
        skipHtml={!allowHtml}
        disallowedElements={DISALLOWED_HTML}
        unwrapDisallowed
      >
        {stripEmptyFencedCodeBlocks(children)}
      </Streamdown>
    </div>
  );
}
