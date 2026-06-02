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
  const visibleToolCallKey = createStableListKey((call: Record<string, unknown>) =>
    toolCallKey(message.id, call)
  );
  const followupKey = createStableListKey((followup: string) =>
    `message-${message.id}-followup-${stableHash(followup)}`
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
              {visibleToolCalls.map((call) => (
                <ToolCallBlock
                  key={visibleToolCallKey(call)}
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
              messageId={message.id}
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
              {visibleToolCalls.map((call) => (
                <ToolCallBlock
                  key={visibleToolCallKey(call)}
                  call={call}
                  defaultOpen={isAutomationChat}
                />
              ))}
            </div>
          ) : null}
        </div>
        {!isUser && grounding.suggested_followups.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {grounding.suggested_followups.map((followup) => (
              <button
                key={followupKey(followup)}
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
  messageId,
  blocks,
  isStreaming,
  isAutomationChat,
}: {
  messageId: number;
  blocks: ContentBlock[];
  isStreaming: boolean;
  isAutomationChat: boolean;
}) {
  // Index of the last text block — only it gets the streaming animation.
  let lastTextIndex = -1;
  blocks.forEach((block, index) => {
    if (block.type === "text") lastTextIndex = index;
  });
  const keyedBlocks = buildKeyedContentBlocks(messageId, blocks, lastTextIndex);

  return (
    <div className="space-y-2">
      {keyedBlocks.map(({ block, key, isLastText }) =>
        block.type === "text" ? (
          <AssistantMarkdown
            key={key}
            content={block.text}
            isAnimating={isStreaming && isLastText}
          />
        ) : (
          <ToolCallBlock key={key} call={block} defaultOpen={isAutomationChat} />
        )
      )}
    </div>
  );
}

function buildKeyedContentBlocks(
  messageId: number,
  blocks: ContentBlock[],
  lastTextIndex: number
): Array<{ block: ContentBlock; key: string; isLastText: boolean }> {
  const uniqueKey = createStableListKey((baseKey: string) => baseKey);
  return blocks.map((block, position) => ({
    block,
    key: uniqueKey(contentBlockKey(messageId, block, blocks, position)),
    isLastText: position === lastTextIndex,
  }));
}

function contentBlockKey(
  messageId: number,
  block: ContentBlock,
  blocks: ContentBlock[],
  position: number
): string {
  if (block.type === "tool_call") {
    return `message-${messageId}-tool-${block.call_id || stableHash(block)}`;
  }

  return [
    `message-${messageId}`,
    "text",
    previousToolCallId(blocks, position) || "start",
    nextToolCallId(blocks, position) || "end",
  ].join("-");
}

function previousToolCallId(
  blocks: ContentBlock[],
  position: number
): string | null {
  for (let i = position - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (block.type === "tool_call") return block.call_id;
  }
  return null;
}

function nextToolCallId(
  blocks: ContentBlock[],
  position: number
): string | null {
  for (let i = position + 1; i < blocks.length; i += 1) {
    const block = blocks[i];
    if (block.type === "tool_call") return block.call_id;
  }
  return null;
}

function toolCallKey(
  messageId: number,
  call: Record<string, unknown>
): string {
  const explicitId =
    stringField(call, "call_id") ||
    stringField(call, "tool_call_id") ||
    stringField(call, "tool_use_id") ||
    stringField(call, "id");
  if (explicitId) return `message-${messageId}-tool-${explicitId}`;

  const toolName = stringField(call, "tool_name") || stringField(call, "name") || "tool";
  return `message-${messageId}-tool-${toolName}-${stableHash(call)}`;
}

function createStableListKey<T>(
  getBaseKey: (value: T) => string
): (value: T) => string {
  const seen = new Map<string, number>();
  return (value: T) => {
    const baseKey = getBaseKey(value);
    const count = seen.get(baseKey) ?? 0;
    seen.set(baseKey, count + 1);
    return count === 0 ? baseKey : `${baseKey}-${count + 1}`;
  };
}

function stringField(
  value: Record<string, unknown>,
  field: string
): string | null {
  const fieldValue = value[field];
  return typeof fieldValue === "string" && fieldValue.length > 0
    ? fieldValue
    : null;
}

function stableHash(value: unknown): string {
  const serialized = stableSerialize(value);
  let hash = 5381;
  for (let i = 0; i < serialized.length; i += 1) {
    hash = (hash * 33) ^ serialized.charCodeAt(i);
  }
  return (hash >>> 0).toString(36);
}

function stableSerialize(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value) ?? String(value);
  }
  if (Array.isArray(value)) return `[${value.map(stableSerialize).join(",")}]`;

  const record = value as Record<string, unknown>;
  return `{${Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableSerialize(record[key])}`)
    .join(",")}}`;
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
          "flex size-7 items-center justify-center rounded-md border text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
          feedbackValue === "thumbs_up" && "border-primary bg-primary/10 text-primary"
        )}
        aria-label="Thumbs up"
        aria-pressed={feedbackValue === "thumbs_up"}
        onClick={() => onFeedback("thumbs_up")}
      >
        <ThumbsUp className="size-3.5" />
      </button>
      <button
        type="button"
        className={cn(
          "flex size-7 items-center justify-center rounded-md border text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
          feedbackValue === "thumbs_down" && "border-primary bg-primary/10 text-primary"
        )}
        aria-label="Thumbs down"
        aria-pressed={feedbackValue === "thumbs_down"}
        onClick={() => onFeedback("thumbs_down")}
      >
        <ThumbsDown className="size-3.5" />
      </button>
    </div>
  );
}
