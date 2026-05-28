"use client";

import { ThumbsDown, ThumbsUp } from "lucide-react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import type {
  ContentBlock,
  ConversationMessage,
  ConversationMessageFeedbackValue,
} from "@/lib/api";
import { SourcePillGroup } from "@/components/ui/source-pill-group";
import { cn } from "@/lib/utils";
import { Brief } from "@/components/brief/registry";
// Side-effect import: registers every shipped block kind with the
// brief registry. Pulled in by the chat renderer (the entry point
// for any structured-brief message) so the dispatch table is hot
// before ``<Brief>`` renders. Keeping this here — rather than inside
// ``registry.tsx`` — avoids a circular-init crash where the kind
// modules try to call ``registerBlock`` before the module-scope
// ``REGISTRY`` Map has been initialized.
import "@/components/brief/kinds";
import {
  extractStructuredBriefEnvelope,
  isStructuredBriefMessage,
} from "@/components/brief/message-routing";
import { STRUCTURED_BRIEF_KIND } from "@/types/automations";
import { extractMessageGrounding, isGraphGroundingToolCall, sourcePillToEvidence } from "./grounding";
import { ToolCallBlock } from "./ToolCallBlock";

/**
 * Render one chat message.
 *
 * Phase 2 of project 014 adds two branches:
 *
 *   - ``isStructuredBriefMessage`` → route to ``<Brief>`` instead of
 *     the markdown ``message.content`` block. The original markdown
 *     fallback is still rendered underneath as a thin "show the agent's
 *     final text" affordance for the strike-2 fallback path where the
 *     brief was coerced.
 *   - ``isAutomationChat`` (passed by the caller) → tool calls open
 *     by default so the user sees the agent's evidence trail without
 *     a click. Per ADR-0019 §2.
 */
export function MessageBubble({
  message,
  feedbackValue,
  onFeedback,
  onFollowupSelect,
  isAutomationChat = false,
}: {
  message: ConversationMessage;
  feedbackValue?: ConversationMessageFeedbackValue;
  onFeedback?: (message: ConversationMessage, value: ConversationMessageFeedbackValue) => void;
  onFollowupSelect?: (text: string) => void;
  // When ``true`` the parent thread is backed by an automation run;
  // tool-call blocks expand by default and the structured-brief
  // dispatch resolves ``automation_kind`` / ``automation_kind_version``
  // from the message before falling back to chat-level context.
  isAutomationChat?: boolean;
}) {
  const isUser = message.role === "user";
  const grounding = extractMessageGrounding(message);
  const sources = grounding.source_pills.map(sourcePillToEvidence);

  const isBrief = isStructuredBriefMessage(message);
  const briefEnvelope = isBrief ? extractStructuredBriefEnvelope(message) : null;

  // Ordered, interleaved body (project: chat markdown + tool ordering).
  // When present, text runs render through Streamdown and tool calls
  // render inline in emission order. Absent on legacy messages → fall
  // back to rendering ``content`` through Streamdown.
  const contentBlocks = message.content_blocks ?? [];
  const hasContentBlocks = !isUser && contentBlocks.length > 0;
  const isStreaming = message.status === "streaming";

  // Filter tool calls: drop the graph-grounding internal call and the
  // structured-brief envelope (which is the brief, not a tool call).
  const visibleToolCalls = (message.tool_calls || []).filter(
    (call) =>
      !isGraphGroundingToolCall(call) &&
      !(
        call &&
        typeof call === "object" &&
        (call as Record<string, unknown>)._kind === STRUCTURED_BRIEF_KIND
      )
  );

  // Brief messages take the full width — no user/assistant bubble
  // chrome — so the cards can breathe.
  if (isBrief && briefEnvelope) {
    return (
      <div data-testid="message-brief" className="flex justify-start">
        <div className="w-full max-w-3xl">
          {message.model && (
            <div className="mb-1 text-xs text-muted-foreground">{message.model}</div>
          )}
          <Brief
            envelope={briefEnvelope}
            kind={message.automation_kind}
            kindVersion={message.automation_kind_version}
          />
          {visibleToolCalls.length > 0 && (
            <div className="mt-3 space-y-2">
              {visibleToolCalls.map((call, index) => (
                <ToolCallBlock
                  key={index}
                  call={call}
                  defaultOpen={isAutomationChat}
                />
              ))}
            </div>
          )}
          {message.status === "complete" && (
            <FeedbackRow
              feedbackValue={feedbackValue}
              onFeedback={(value) => onFeedback?.(message, value)}
            />
          )}
        </div>
      </div>
    );
  }

  return (
    <div className={isUser ? "flex justify-end" : "flex justify-start"}>
      <div
        className={
          isUser
            ? "max-w-[92%] sm:max-w-[85%] md:max-w-[78%]"
            : "max-w-[94%] sm:max-w-[88%] md:max-w-[82%]"
        }
      >
        {!isUser && message.model && (
          <div className="mb-1 text-xs text-muted-foreground">{message.model}</div>
        )}
        <div
          className={
            isUser
              ? "rounded-2xl bg-primary px-4 py-2.5 text-sm leading-6 text-primary-foreground"
              : "rounded-2xl border bg-card px-4 py-2.5 text-sm leading-6 text-card-foreground"
          }
        >
          {isUser ? (
            <div className="whitespace-pre-wrap">{message.content}</div>
          ) : hasContentBlocks ? (
            <InterleavedBlocks
              blocks={contentBlocks}
              isStreaming={isStreaming}
              isAutomationChat={isAutomationChat}
            />
          ) : (
            // Fallback for legacy messages with no content_blocks: still
            // render markdown (+ GFM tables) through Streamdown instead
            // of raw text. The flat tool-call list renders below.
            <AssistantMarkdown content={message.content} isAnimating={isStreaming} />
          )}
          {!isUser && sources.length > 0 && (
            <div className="mt-3">
              <SourcePillGroup
                sources={sources}
                drawerTitle="Chat evidence"
                drawerDescription="Review graph-grounded sources and asker visibility."
                openOnHover={false}
              />
            </div>
          )}
          {!isUser && grounding.per_asker_addenda.length > 0 && (
            <div
              data-testid="chat-per-asker-addenda"
              className="mt-3 border-l-2 border-surface-success-border bg-surface-personal px-3 py-2 text-xs text-foreground"
            >
              <div className="font-semibold uppercase tracking-wide text-muted-foreground">
                Per-Asker Addenda
              </div>
              <div className="mt-1 space-y-1">
                {grounding.per_asker_addenda.map((item) => (
                  <p key={item.id}>{item.text}</p>
                ))}
              </div>
            </div>
          )}
          {/* Flat tool-call list — only in the legacy fallback path.
              When content_blocks is present, tool calls are already
              interleaved inline via <InterleavedBlocks>. */}
          {!hasContentBlocks && visibleToolCalls.length ? (
            <div className="mt-3 space-y-2">
              {visibleToolCalls.map((call, index) => (
                <ToolCallBlock
                  key={index}
                  call={call}
                  defaultOpen={isAutomationChat}
                />
              ))}
            </div>
          ) : null}
        </div>
        {!isUser && grounding.suggested_followups.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {grounding.suggested_followups.map((followup, index) => (
              <button
                key={`${index}-${followup}`}
                type="button"
                className="rounded-md border bg-background px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                onClick={() => onFollowupSelect?.(followup)}
              >
                {followup}
              </button>
            ))}
          </div>
        )}
        {!isUser && message.status === "complete" && (
          <FeedbackRow
            feedbackValue={feedbackValue}
            onFeedback={(value) => onFeedback?.(message, value)}
          />
        )}
      </div>
    </div>
  );
}

/**
 * Shared markdown renderer for assistant text. Streamdown bundles
 * ``remark-gfm`` in its default remark plugins, so GFM tables, task
 * lists, and strikethrough render out of the box. ``isAnimating``
 * drives the streaming caret/animation on the trailing text block.
 */
function AssistantMarkdown({
  content,
  isAnimating = false,
}: {
  content: string;
  isAnimating?: boolean;
}) {
  return (
    <Streamdown
      className="prose prose-sm max-w-none dark:prose-invert [&_code]:text-xs [&_pre]:rounded [&_pre]:bg-background [&_pre]:p-3 [&_table]:my-2 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_td]:border [&_td]:px-2 [&_td]:py-1"
      plugins={{ code }}
      isAnimating={isAnimating}
    >
      {content}
    </Streamdown>
  );
}

/**
 * Render an assistant message's ordered ``content_blocks`` inline, in
 * model-emission order: ``text`` blocks through {@link AssistantMarkdown},
 * ``tool_call`` blocks through {@link ToolCallBlock}. The trailing text
 * block animates while the message is still streaming.
 */
function InterleavedBlocks({
  blocks,
  isStreaming,
  isAutomationChat,
}: {
  blocks: ContentBlock[];
  isStreaming: boolean;
  isAutomationChat: boolean;
}) {
  // Index of the last text block — only it gets the streaming animation.
  let lastTextIndex = -1;
  blocks.forEach((block, index) => {
    if (block.type === "text") lastTextIndex = index;
  });

  return (
    <div className="space-y-2">
      {blocks.map((block, index) =>
        block.type === "text" ? (
          <AssistantMarkdown
            key={index}
            content={block.text}
            isAnimating={isStreaming && index === lastTextIndex}
          />
        ) : (
          <ToolCallBlock key={index} call={block} defaultOpen={isAutomationChat} />
        )
      )}
    </div>
  );
}

function FeedbackRow({
  feedbackValue,
  onFeedback,
}: {
  feedbackValue?: ConversationMessageFeedbackValue;
  onFeedback: (value: ConversationMessageFeedbackValue) => void;
}) {
  return (
    <div className="mt-2 flex items-center gap-1">
      <button
        type="button"
        className={cn(
          "flex h-7 w-7 items-center justify-center rounded-md border text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
          feedbackValue === "thumbs_up" && "border-primary bg-primary/10 text-primary"
        )}
        aria-label="Thumbs up"
        aria-pressed={feedbackValue === "thumbs_up"}
        onClick={() => onFeedback("thumbs_up")}
      >
        <ThumbsUp className="h-3.5 w-3.5" />
      </button>
      <button
        type="button"
        className={cn(
          "flex h-7 w-7 items-center justify-center rounded-md border text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
          feedbackValue === "thumbs_down" && "border-primary bg-primary/10 text-primary"
        )}
        aria-label="Thumbs down"
        aria-pressed={feedbackValue === "thumbs_down"}
        onClick={() => onFeedback("thumbs_down")}
      >
        <ThumbsDown className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
