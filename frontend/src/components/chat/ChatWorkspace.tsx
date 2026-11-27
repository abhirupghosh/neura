"use client";

import React, { useCallback, useEffect, useMemo, useReducer } from "react";
import useSWR from "swr";
import {
  FolderKanban,
  GitBranch,
  MessagesSquare,
  MessageSquare,
  MessageSquarePlus,
  Network,
} from "lucide-react";
import { useSession } from "@/lib/auth/client";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import {
  createConversation,
  getChatDefaults,
  getConversationMessages,
  listConversations,
  sendConversationMessage,
  submitConversationMessageFeedback,
  type Conversation,
  type ConversationMessage,
  type ConversationMessageFeedbackValue,
  type ConversationSSEEvent,
} from "@/lib/api";
import type { Artifact } from "@/lib/types";
import { ChatSidebar } from "./ChatSidebar";
import { Composer } from "./Composer";
import { ErrorBanner } from "./ErrorBanner";
import { MessageList } from "./MessageList";
import { isSupportedModel, type ReasoningEffort } from "./IntelligencePicker";
import { extractMessageGrounding } from "./grounding";
import { applyContentBlockEvent, finalizeContentBlocks } from "./content-blocks";

const DEFAULT_REASONING: ReasoningEffort = "medium";

function parseSSE(buffer: string): { events: ConversationSSEEvent[]; rest: string } {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() || "";
  const events: ConversationSSEEvent[] = [];
  for (const part of parts) {
    for (const line of part.split("\n")) {
      if (line.startsWith("data: ")) {
        events.push(JSON.parse(line.slice(6)) as ConversationSSEEvent);
        break;
      }
    }
  }
  return { events, rest };
}

interface ChatState {
  activeId: number | null;
  messages: ConversationMessage[];
  input: string;
  userModel: string;
  userReasoningEffort: ReasoningEffort | null;
  selectedArtifacts: Artifact[];
  feedbackByMessageId: Record<number, ConversationMessageFeedbackValue>;
  isSending: boolean;
  error: { type: string; message?: string } | null;
}

const INITIAL_CHAT_STATE: ChatState = {
  activeId: null,
  messages: [],
  input: "",
  userModel: "",
  userReasoningEffort: null,
  selectedArtifacts: [],
  feedbackByMessageId: {},
  isSending: false,
  error: null,
};

type ChatAction =
  | { type: "patch"; patch: Partial<ChatState> }
  | {
      type: "messages";
      update: (current: ConversationMessage[]) => ConversationMessage[];
    }
  | {
      type: "feedback";
      update: (
        current: Record<number, ConversationMessageFeedbackValue>,
      ) => Record<number, ConversationMessageFeedbackValue>;
    };

function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "patch":
      return { ...state, ...action.patch };
    case "messages":
      return { ...state, messages: action.update(state.messages) };
    case "feedback":
      return {
        ...state,
        feedbackByMessageId: action.update(state.feedbackByMessageId),
      };
  }
}

export function ChatWorkspace({
  projectId = null,
}: {
  projectId?: string | null;
}) {
  const { data: session } = useSession();
  const userName = session?.user?.name ?? "";
  const [state, dispatchChat] = useReducer(chatReducer, INITIAL_CHAT_STATE);
  const {
    activeId,
    messages,
    input,
    userModel,
    userReasoningEffort,
    selectedArtifacts,
    feedbackByMessageId,
    isSending,
    error,
  } = state;
  const patchChat = useCallback(
    (patch: Partial<ChatState>) => dispatchChat({ type: "patch", patch }),
    [],
  );
  const updateMessages = useCallback(
    (update: (current: ConversationMessage[]) => ConversationMessage[]) =>
      dispatchChat({ type: "messages", update }),
    [],
  );
  const updateFeedback = useCallback(
    (
      update: (
        current: Record<number, ConversationMessageFeedbackValue>,
      ) => Record<number, ConversationMessageFeedbackValue>,
    ) => dispatchChat({ type: "feedback", update }),
    [],
  );
  const isProjectChat = Boolean(projectId);
  const scopeLabel = isProjectChat ? "Project chat" : "Personal chat";
  const scopeDescription = isProjectChat
    ? "This conversation is saved to the current project."
    : "This conversation is private to your personal workspace.";
  const ScopeIcon = isProjectChat ? FolderKanban : MessageSquare;

  const { data: defaults } = useSWR(["chat-defaults"], getChatDefaults);
  const model = userModel || defaults?.default_model || "";
  const reasoningEffort =
    userReasoningEffort ??
    defaults?.default_reasoning_effort ??
    DEFAULT_REASONING;
  const swrKey = projectId ? ["project-conversations", projectId] : ["personal-conversations"];
  const { data: conversationData, mutate } = useSWR(swrKey, () =>
    listConversations(projectId || undefined, { personalOnly: !projectId })
  );
  const conversations = Array.isArray(conversationData) ? conversationData : [];

  const conversationById = useMemo(
    () =>
      new Map(
        conversations.map((conversation) => [conversation.id, conversation]),
      ),
    [conversations],
  );
  const activeConversation = useMemo(
    () => (activeId ? conversationById.get(activeId) ?? null : null),
    [activeId, conversationById],
  );
  const activeGraphContext = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const message = messages[index];
      if (message.role === "user") continue;
      const context = extractMessageGrounding(message).graph_context;
      if (context && (context.entities.length > 0 || context.trace.length > 0)) {
        return context;
      }
    }
    return null;
  }, [messages]);

  useEffect(() => {
    if (isSending) {
      return;
    }
    if (activeId) {
      let cancelled = false;
      patchChat({ feedbackByMessageId: {} });
      getConversationMessages(activeId)
        .then((loaded) => {
          if (!cancelled) {
            patchChat({ messages: loaded });
          }
        })
        .catch(console.error);
      return () => {
        cancelled = true;
      };
    } else {
      patchChat({ messages: [], feedbackByMessageId: {} });
    }
  }, [activeId, isSending, patchChat]);

  useEffect(() => {
    function focusComposer(event: KeyboardEvent) {
      if (event.key === "/" && !(event.target instanceof HTMLTextAreaElement)) {
        event.preventDefault();
        document.querySelector<HTMLTextAreaElement>("[aria-label='Message composer']")?.focus();
      }
    }
    window.addEventListener("keydown", focusComposer);
    return () => window.removeEventListener("keydown", focusComposer);
  }, []);

  const startConversation = useCallback(async (): Promise<Conversation> => {
    const created = await createConversation({
      project_id: projectId,
      title: input.trim().slice(0, 50) || "New chat",
    });
    await mutate();
    patchChat({ activeId: created.id });
    return created;
  }, [input, mutate, patchChat, projectId]);

  async function handleSend() {
    const text = input.trim();
    if (!text || isSending) return;
    const attachments = selectedArtifacts.map((artifact) => ({ artifact_id: artifact.id }));
    patchChat({
      input: "",
      selectedArtifacts: [],
      error: null,
      isSending: true,
    });

    try {
      const conversation = activeConversation || (await startConversation());
      const optimisticUser: ConversationMessage = {
        id: Date.now(),
        conversation_id: conversation.id,
        role: "user",
        content: text,
        status: "complete",
      };
      updateMessages((current) => [...current, optimisticUser]);

      const response = await sendConversationMessage(conversation.id, {
        message: text,
        // Only catalog ids are sent; anything else lets the backend pick its default.
        model: isSupportedModel(model) ? model : undefined,
        reasoning_effort:
          defaults || userReasoningEffort ? reasoningEffort : undefined,
        attachments,
      });
      const reader = response.body?.getReader();
      if (!reader) throw new Error("Missing SSE stream");
      const decoder = new TextDecoder();
      let buffer = "";
      let assistantId = 0;
      let postStreamMessages: Promise<ConversationMessage[]> | null = null;

      for (;;) {
        // react-doctor-disable-next-line react-doctor/async-await-in-loop -- Stream chunks must be read sequentially from the browser reader.
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parsed = parseSSE(buffer);
        buffer = parsed.rest;
        for (const event of parsed.events) {
          if (event.type === "message.created") {
            assistantId = Number(event.message_id);
            updateMessages((current) => [
              ...current,
              {
                id: assistantId,
                conversation_id: conversation.id,
                role: "assistant",
                content: "",
                content_blocks: [],
                status: "streaming",
              },
            ]);
          } else if (event.type === "message.delta") {
            updateMessages((current) =>
              current.map((message) =>
                message.id === Number(event.message_id)
                  ? {
                      ...message,
                      content: `${message.content}${event.delta}`,
                      // Build the ordered, interleaved body live. The
                      // backend mirrors this so the post-``done`` refetch
                      // matches the streaming view.
                      content_blocks: applyContentBlockEvent(
                        message.content_blocks || [],
                        event
                      ),
                    }
                  : message
              )
            );
          } else if (event.type === "tool.start" || event.type === "tool.result") {
            updateMessages((current) =>
              current.map((message) =>
                message.id === assistantId
                  ? {
                      ...message,
                      // KEEP the raw flat tool_calls array for grounding
                      // / brief extraction and back-compat.
                      tool_calls: [...(message.tool_calls || []), event],
                      // Merge into the interleaved content_blocks (excludes
                      // graph-grounding / brief envelopes internally).
                      content_blocks: applyContentBlockEvent(
                        message.content_blocks || [],
                        event
                      ),
                    }
                  : message
              )
            );
          } else if (event.type === "done") {
            updateMessages((current) =>
              current.map((message) =>
                message.id === Number(event.message_id)
                  ? {
                      ...message,
                      status: "complete",
                      model: event.model,
                      content_blocks: finalizeContentBlocks(
                        message.content_blocks || []
                      ),
                    }
                  : message
              )
            );
            postStreamMessages = Promise.all([
              getConversationMessages(conversation.id),
              mutate(),
            ]).then(([loaded]) => loaded);
          } else if (event.type === "error") {
            patchChat({ error: { type: event.error_type, message: event.message } });
          }
        }
      }
      if (postStreamMessages) {
        patchChat({ messages: await postStreamMessages });
      }
    } catch (err) {
      patchChat({
        input: text,
        error: { type: "bad_request", message: String(err) },
      });
    } finally {
      patchChat({ isSending: false });
    }
  }

  const composer = (
    <Composer
      value={input}
      onChange={(value) => patchChat({ input: value })}
      onSubmit={handleSend}
      model={model}
      reasoningEffort={reasoningEffort}
      onModelChange={(nextModel) => patchChat({ userModel: nextModel })}
      onReasoningEffortChange={(effort) => {
        patchChat({ userReasoningEffort: effort });
      }}
      projectId={projectId}
      selectedArtifacts={selectedArtifacts}
      onSelectedArtifactsChange={(artifacts) =>
        patchChat({ selectedArtifacts: artifacts })
      }
      disabled={isSending}
    />
  );

  const sidebar = (
    <ChatSidebar
      conversations={conversations}
      activeId={activeId}
      onSelect={(nextId) => patchChat({ activeId: nextId })}
      onNew={() => patchChat({ activeId: null })}
    />
  );

  const headerTitle = activeConversation?.title || "Chat";

  const handleFollowupSelect = useCallback((text: string) => {
    patchChat({ input: text });
    document.querySelector<HTMLTextAreaElement>("[aria-label='Message composer']")?.focus();
  }, [patchChat]);

  const handleFeedback = useCallback(
    async (message: ConversationMessage, value: ConversationMessageFeedbackValue) => {
      if (feedbackByMessageId[message.id] === value) {
        return;
      }
      updateFeedback((current) => ({ ...current, [message.id]: value }));
      try {
        await submitConversationMessageFeedback(message.conversation_id, message.id, value);
      } catch (err) {
        updateFeedback((current) => {
          const next = { ...current };
          delete next[message.id];
          return next;
        });
        patchChat({ error: { type: "bad_request", message: String(err) } });
      }
    },
    [feedbackByMessageId, patchChat, updateFeedback],
  );

  return (
    <div className="flex h-[calc(100dvh-3.5rem)] w-full min-w-0 overflow-hidden md:size-full">
      {sidebar}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col bg-background">
        <ChatHeader
          conversations={conversations}
          activeId={activeId}
          scopeLabel={scopeLabel}
          ScopeIcon={ScopeIcon}
          headerTitle={headerTitle}
          onSelect={(nextId) => patchChat({ activeId: nextId })}
          onNew={() => patchChat({ activeId: null })}
        />

        <div className="flex min-h-0 flex-1">
          <div className="flex min-w-0 flex-1 flex-col">
            {activeId ? (
              <MessageList
                messages={messages}
                feedbackByMessageId={feedbackByMessageId}
                onFeedback={handleFeedback}
                onFollowupSelect={handleFollowupSelect}
                automationRunId={activeConversation?.automation_run_id ?? null}
              />
            ) : (
              <ChatEmptyState
                userName={userName}
                scopeDescription={scopeDescription}
                composer={composer}
              />
            )}

            {activeId && (
              <div className="border-t bg-background px-4 py-3 pb-safe md:px-8">
                <div className="mx-auto max-w-3xl space-y-3">
                  {error && <ErrorBanner errorType={error.type} message={error.message} />}
                  {composer}
                </div>
              </div>
            )}
          </div>
          <GraphContextPanel context={activeGraphContext} />
        </div>
      </div>
    </div>
  );
}

interface ChatHeaderProps {
  conversations: Conversation[];
  activeId: number | null;
  scopeLabel: string;
  ScopeIcon: React.ElementType;
  headerTitle: string;
  onSelect: (id: number) => void;
  onNew: () => void;
}

function ChatHeader({
  conversations,
  activeId,
  scopeLabel,
  ScopeIcon,
  headerTitle,
  onSelect,
  onNew,
}: ChatHeaderProps) {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b border-foreground/70 bg-background px-4 md:px-6">
      <div className="flex items-center gap-2">
        <Sheet>
          <SheetTrigger asChild>
            <Button
              type="button"
              variant="outline-strong"
              size="icon"
              className="size-11 lg:hidden"
              aria-label="Conversations"
            >
              <MessagesSquare className="size-5" />
            </Button>
          </SheetTrigger>
          <SheetContent
            side="left"
            className="w-80 p-0"
            aria-describedby={undefined}
          >
            <SheetTitle className="sr-only">Chat conversations</SheetTitle>
            <ChatSidebar
              conversations={conversations}
              activeId={activeId}
              onSelect={onSelect}
              onNew={onNew}
              className="block size-full border-r-0"
            />
          </SheetContent>
        </Sheet>
        <div className="flex min-w-0 items-center gap-3">
          <ScopeIcon className="size-4 shrink-0 text-muted-foreground max-lg:hidden" />
          <div className="min-w-0 truncate font-heading text-h6 text-foreground">
            {headerTitle}
          </div>
          <span className="hidden shrink-0 font-mono text-caption uppercase text-muted-foreground sm:inline">
            {scopeLabel}
          </span>
        </div>
      </div>
      <Button
        type="button"
        variant="outline-strong"
        size="icon"
        className="size-11 lg:hidden"
        onClick={onNew}
        aria-label={`Start new ${scopeLabel.toLowerCase()}`}
        title={`Start new ${scopeLabel.toLowerCase()}`}
      >
        <MessageSquarePlus className="size-5" />
      </Button>
    </header>
  );
}

interface ChatEmptyStateProps {
  userName: string;
  scopeDescription: string;
  composer: React.ReactNode;
}

function ChatEmptyState({ userName, scopeDescription, composer }: ChatEmptyStateProps) {
  return (
    <div className="flex flex-1 flex-col px-4 pb-safe-min md:items-center md:justify-center">
      <div className="flex w-full max-w-3xl flex-1 flex-col md:block md:flex-none">
        <div className="my-auto text-center md:mb-8 md:my-0">
          <div className="font-heading text-h2 text-foreground">
            Good to see you{userName ? `, ${userName}` : ""}.
          </div>
          <p className="mt-2 text-body-sm text-muted-foreground">{scopeDescription}</p>
        </div>
        {composer}
      </div>
    </div>
  );
}

function GraphContextPanel({
  context,
}: {
  context: {
    entities: Array<{
      id: string;
      type: string;
      label: string;
      subtitle?: string | null;
      source_system?: string | null;
    }>;
    trace: Array<{
      id: string;
      title: string;
      description?: string | null;
      source_system?: string | null;
      url?: string | null;
    }>;
  } | null;
}) {
  if (!context || (!context.entities.length && !context.trace.length)) {
    return null;
  }

  return (
    <aside
      data-testid="chat-graph-context-panel"
      className="hidden w-80 shrink-0 overflow-y-auto overscroll-none border-l bg-background p-4 xl:block"
    >
      <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-foreground">
        <Network className="size-4 text-muted-foreground" />
        Graph context
      </div>
      <div className="space-y-5">
        <section>
          <div className="mb-2 text-xs font-semibold uppercase text-muted-foreground">
            Linked entities
          </div>
          <div className="space-y-2">
            {context.entities.map((entity) => (
              <div key={entity.id} className="rounded-md border px-3 py-2">
                <div className="truncate text-sm font-medium text-foreground">{entity.label}</div>
                <div className="mt-0.5 text-xs text-muted-foreground">
                  {entity.type}
                  {entity.subtitle ? ` - ${entity.subtitle}` : ""}
                </div>
              </div>
            ))}
          </div>
        </section>

        <section>
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase text-muted-foreground">
            <GitBranch className="size-3.5" />
            Trace
          </div>
          <div className="space-y-2">
            {context.trace.map((item) => (
              <div key={item.id} className="rounded-md border px-3 py-2">
                <div className="text-sm font-medium text-foreground">{item.title}</div>
                {item.description && (
                  <div className="mt-1 text-xs leading-5 text-muted-foreground">
                    {item.description}
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      </div>
    </aside>
  );
}
