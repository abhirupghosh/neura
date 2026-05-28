"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import {
  FolderKanban,
  GitBranch,
  Menu,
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
import type { ReasoningEffort } from "./IntelligencePicker";
import { extractMessageGrounding } from "./grounding";
import { applyContentBlockEvent, finalizeContentBlocks } from "./content-blocks";

const DEFAULT_REASONING: ReasoningEffort = "medium";

function parseSSE(buffer: string): { events: ConversationSSEEvent[]; rest: string } {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() || "";
  const events = parts
    .map((part) => part.split("\n").find((line) => line.startsWith("data: ")))
    .filter(Boolean)
    .map((line) => JSON.parse(line!.slice(6)) as ConversationSSEEvent);
  return { events, rest };
}

export function ChatWorkspace({
  projectId = null,
}: {
  projectId?: string | null;
}) {
  const { data: session } = useSession();
  const userName = session?.user?.name || "User";
  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [input, setInput] = useState("");
  const [model, setModel] = useState("");
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>(DEFAULT_REASONING);
  const [reasoningEffortDirty, setReasoningEffortDirty] = useState(false);
  const [selectedArtifacts, setSelectedArtifacts] = useState<Artifact[]>([]);
  const [feedbackByMessageId, setFeedbackByMessageId] = useState<
    Record<number, ConversationMessageFeedbackValue>
  >({});
  const [defaultsApplied, setDefaultsApplied] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<{ type: string; message?: string } | null>(null);
  const isProjectChat = Boolean(projectId);
  const scopeLabel = isProjectChat ? "Project chat" : "Personal chat";
  const scopeDescription = isProjectChat
    ? "This conversation is saved to the current project."
    : "This conversation is private to your personal workspace.";
  const ScopeIcon = isProjectChat ? FolderKanban : MessageSquare;

  const { data: defaults } = useSWR(["chat-defaults"], getChatDefaults);
  const swrKey = projectId ? ["project-conversations", projectId] : ["personal-conversations"];
  const { data: conversations = [], mutate } = useSWR(swrKey, () =>
    listConversations(projectId || undefined, { personalOnly: !projectId })
  );

  const activeConversation = useMemo(
    () => conversations.find((conversation) => conversation.id === activeId) || null,
    [activeId, conversations]
  );
  const activeGraphContext = useMemo(() => {
    for (const message of [...messages].reverse()) {
      if (message.role === "user") continue;
      const context = extractMessageGrounding(message).graph_context;
      if (context && (context.entities.length > 0 || context.trace.length > 0)) {
        return context;
      }
    }
    return null;
  }, [messages]);

  useEffect(() => {
    if (defaults && !defaultsApplied) {
      setModel((current) => current || defaults.default_model);
      setReasoningEffort((current) =>
        reasoningEffortDirty ? current : defaults.default_reasoning_effort
      );
      setDefaultsApplied(true);
    }
  }, [defaults, defaultsApplied, reasoningEffortDirty]);

  useEffect(() => {
    if (isSending) {
      return;
    }
    if (activeId) {
      let cancelled = false;
      setFeedbackByMessageId({});
      getConversationMessages(activeId)
        .then((loaded) => {
          if (!cancelled) {
            setMessages(loaded);
          }
        })
        .catch(console.error);
      return () => {
        cancelled = true;
      };
    } else {
      setMessages([]);
      setFeedbackByMessageId({});
    }
  }, [activeId, isSending]);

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
    setActiveId(created.id);
    return created;
  }, [input, mutate, projectId]);

  async function handleSend() {
    const text = input.trim();
    if (!text || isSending) return;
    const attachments = selectedArtifacts.map((artifact) => ({ artifact_id: artifact.id }));
    setInput("");
    setSelectedArtifacts([]);
    setError(null);
    setIsSending(true);

    try {
      const conversation = activeConversation || (await startConversation());
      const optimisticUser: ConversationMessage = {
        id: Date.now(),
        conversation_id: conversation.id,
        role: "user",
        content: text,
        status: "complete",
      };
      setMessages((current) => [...current, optimisticUser]);

      const response = await sendConversationMessage(conversation.id, {
        message: text,
        model: model || undefined,
        reasoning_effort: defaultsApplied || reasoningEffortDirty ? reasoningEffort : undefined,
        attachments,
      });
      const reader = response.body?.getReader();
      if (!reader) throw new Error("Missing SSE stream");
      const decoder = new TextDecoder();
      let buffer = "";
      let assistantId = 0;

      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parsed = parseSSE(buffer);
        buffer = parsed.rest;
        for (const event of parsed.events) {
          if (event.type === "message.created") {
            assistantId = Number(event.message_id);
            setMessages((current) => [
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
            setMessages((current) =>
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
            setMessages((current) =>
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
            setMessages((current) =>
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
            await mutate();
            const loaded = await getConversationMessages(conversation.id);
            setMessages(loaded);
          } else if (event.type === "error") {
            setError({ type: event.error_type, message: event.message });
          }
        }
      }
    } catch (err) {
      setInput(text);
      setError({ type: "bad_request", message: String(err) });
    } finally {
      setIsSending(false);
    }
  }

  const composer = (
    <Composer
      value={input}
      onChange={setInput}
      onSubmit={handleSend}
      model={model}
      reasoningEffort={reasoningEffort}
      onModelChange={setModel}
      onReasoningEffortChange={(effort) => {
        setReasoningEffort(effort);
        setReasoningEffortDirty(true);
      }}
      projectId={projectId}
      selectedArtifacts={selectedArtifacts}
      onSelectedArtifactsChange={setSelectedArtifacts}
      disabled={isSending}
    />
  );

  const sidebar = (
    <ChatSidebar
      conversations={conversations}
      activeId={activeId}
      onSelect={setActiveId}
      onNew={() => setActiveId(null)}
    />
  );

  const headerTitle = activeConversation?.title || "New conversation";

  const handleFollowupSelect = useCallback((text: string) => {
    setInput(text);
    document.querySelector<HTMLTextAreaElement>("[aria-label='Message composer']")?.focus();
  }, []);

  const handleFeedback = useCallback(
    async (message: ConversationMessage, value: ConversationMessageFeedbackValue) => {
      if (feedbackByMessageId[message.id] === value) {
        return;
      }
      setFeedbackByMessageId((current) => ({ ...current, [message.id]: value }));
      try {
        await submitConversationMessageFeedback(message.conversation_id, message.id, value);
      } catch (err) {
        setFeedbackByMessageId((current) => {
          const next = { ...current };
          delete next[message.id];
          return next;
        });
        setError({ type: "bad_request", message: String(err) });
      }
    },
    [feedbackByMessageId]
  );

  return (
    <div className="flex h-full w-full min-w-0 overflow-hidden">
      {sidebar}
      <div className="flex min-w-0 flex-1 flex-col bg-background">
        <header className="flex h-14 shrink-0 items-center justify-between border-b bg-background px-4 md:px-6">
          <div className="flex items-center gap-2">
            <Sheet>
              <SheetTrigger asChild>
                <Button type="button" variant="ghost" size="icon" className="lg:hidden">
                  <Menu className="h-4 w-4" />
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
                  onSelect={setActiveId}
                  onNew={() => setActiveId(null)}
                  className="block h-full w-full border-r-0"
                />
              </SheetContent>
            </Sheet>
            <div className="flex min-w-0 items-center gap-3">
              <ScopeIcon className="h-4 w-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 truncate text-sm font-semibold text-foreground">
                {headerTitle}
              </div>
              <span className="hidden shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground sm:inline-block">
                {scopeLabel}
              </span>
            </div>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={() => setActiveId(null)}
            aria-label={`Start new ${scopeLabel.toLowerCase()}`}
            title={`Start new ${scopeLabel.toLowerCase()}`}
          >
            <MessageSquarePlus className="h-4 w-4" />
          </Button>
        </header>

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
              <div className="flex flex-1 items-center justify-center px-4 pb-safe">
                <div className="w-full max-w-3xl">
                  <div className="mb-6 text-center">
                    <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-md border bg-card text-muted-foreground shadow-sm">
                      <ScopeIcon className="h-5 w-5" />
                    </div>
                    <div className="text-2xl font-semibold text-foreground">
                      Good to see you, {userName}.
                    </div>
                    <p className="mt-2 text-sm text-muted-foreground">{scopeDescription}</p>
                  </div>
                  {composer}
                </div>
              </div>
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
      className="hidden w-80 shrink-0 overflow-y-auto border-l bg-background px-4 py-4 xl:block"
    >
      <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-foreground">
        <Network className="h-4 w-4 text-muted-foreground" />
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
            <GitBranch className="h-3.5 w-3.5" />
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
