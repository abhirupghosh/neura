"use client";

import { useEffect, useRef, useState } from "react";
import { useSession } from "@/lib/auth/client";
import { Hash, MessageSquare, Plus, Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { ChatMessage } from "@/components/chat-message";
import { sendChatMessage, listChatSessions, getChatSessionMessages, connectSSE } from "@/lib/api";
import type { PlaygroundMessage, ToolCallEvent, ToolResultEvent, AgentDelegateEvent } from "@/lib/types";

interface ChatSession {
  session_id: string;
  title: string;
  created_at: string;
  message_count: number;
  source?: string;
}

export default function ChatPage() {
  const { data: session } = useSession();
  const userName = session?.user?.name || "User";
  const initials = userName
    .split(" ")
    .map((n) => n[0])
    .join("")
    .toUpperCase();

  const [messages, setMessages] = useState<PlaygroundMessage[]>([]);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSource, setActiveSource] = useState<string | undefined>();
  const scrollRef = useRef<HTMLDivElement>(null);
  const esRef = useRef<EventSource | null>(null);

  // Load session list
  useEffect(() => {
    listChatSessions().then(setSessions).catch(console.error);
  }, []);

  // Cleanup EventSource on unmount
  useEffect(() => {
    return () => { esRef.current?.close(); };
  }, []);

  // Auto-scroll to bottom
  useEffect(() => {
    scrollRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  async function handleSend() {
    const text = input.trim();
    if (!text || isSending) return;

    setInput("");

    // Generate session ID client-side for new chats so we can connect SSE before POST
    const sid = sessionId ?? crypto.randomUUID().replace(/-/g, "").slice(0, 12);
    const isNewSession = !sessionId;
    if (isNewSession) setSessionId(sid);

    // Add user message + thinking placeholder
    const userMsg: PlaygroundMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content: text,
      timestamp: new Date().toISOString(),
    };
    const thinkingMsg: PlaygroundMessage = {
      id: crypto.randomUUID(),
      role: "assistant",
      content: "",
      timestamp: new Date().toISOString(),
      isStreaming: true,
    };
    setMessages((prev) => [...prev, userMsg, thinkingMsg]);
    setIsSending(true);

    // Helper: update the last assistant message in-place
    const updateLastAssistant = (
      updater: (msg: PlaygroundMessage) => PlaygroundMessage
    ) => {
      setMessages((prev) => {
        const idx = prev.length - 1;
        if (idx < 0 || prev[idx].role !== "assistant") return prev;
        const updated = [...prev];
        updated[idx] = updater(updated[idx]);
        return updated;
      });
    };

    // Track whether SSE delivered a terminal event
    let sseCompleted = false;

    // Close any previous EventSource
    esRef.current?.close();

    // Connect SSE before firing POST so no events are missed
    esRef.current = connectSSE(
      sid,
      (event: string, data: unknown) => {
        const d = data as Record<string, unknown>;
        switch (event) {
          case "thinking":
            // No-op — placeholder already shows dots via isStreaming && !content
            break;
          case "tool_call":
            updateLastAssistant((msg) => ({
              ...msg,
              toolCalls: [
                ...(msg.toolCalls ?? []),
                { tool_name: d.tool_name as string, input: d.input as string } satisfies ToolCallEvent,
              ],
            }));
            break;
          case "tool_result":
            updateLastAssistant((msg) => ({
              ...msg,
              toolResults: [
                ...(msg.toolResults ?? []),
                { tool_name: d.tool_name as string, output: d.output as string } satisfies ToolResultEvent,
              ],
            }));
            break;
          case "agent_delegate":
            updateLastAssistant((msg) => ({
              ...msg,
              agentDelegations: [
                ...(msg.agentDelegations ?? []),
                { agent_type: d.agent_type as string, prompt: d.prompt as string } satisfies AgentDelegateEvent,
              ],
            }));
            break;
          case "complete":
            sseCompleted = true;
            updateLastAssistant((msg) => ({
              ...msg,
              content: (d.text as string) ?? msg.content,
              isStreaming: false,
            }));
            esRef.current?.close();
            esRef.current = null;
            setIsSending(false);
            break;
          case "error":
            sseCompleted = true;
            updateLastAssistant((msg) => ({
              ...msg,
              content: `**Error:** ${(d.message as string) || "Unknown error"}`,
              isStreaming: false,
            }));
            esRef.current?.close();
            esRef.current = null;
            setIsSending(false);
            break;
        }
      },
      () => {
        // SSE connection error — close and let the POST promise handle it
        esRef.current?.close();
        esRef.current = null;
      }
    );

    // Fire POST (non-blocking relative to SSE)
    sendChatMessage({ message: text, session_id: sid })
      .then((result) => {
        if (isNewSession) {
          listChatSessions().then(setSessions).catch(console.error);
        }
        // If SSE already delivered the complete event, nothing to do.
        // Otherwise fall back to the POST response.
        if (!sseCompleted && result.message) {
          updateLastAssistant((msg) =>
            msg.isStreaming
              ? {
                  ...msg,
                  id: result.message!.id,
                  content: result.message!.content,
                  timestamp: result.message!.timestamp,
                  isStreaming: false,
                }
              : msg
          );
          esRef.current?.close();
          esRef.current = null;
          setIsSending(false);
        }
      })
      .catch((err) => {
        if (!sseCompleted) {
          updateLastAssistant((msg) =>
            msg.isStreaming
              ? {
                  ...msg,
                  content: `**Error:** Failed to send message. ${err}`,
                  isStreaming: false,
                }
              : msg
          );
          esRef.current?.close();
          esRef.current = null;
          setIsSending(false);
        }
      });
  }

  async function loadSession(id: string) {
    esRef.current?.close();
    esRef.current = null;
    setSessionId(id);
    const found = sessions.find((s) => s.session_id === id);
    setActiveSource(found?.source);
    try {
      const msgs = await getChatSessionMessages(id);
      setMessages(
        msgs.map((m) => ({
          id: m.id,
          role: m.role as "user" | "assistant",
          content: m.content,
          timestamp: m.timestamp,
          isStreaming: false,
        }))
      );
    } catch {
      setMessages([]);
    }
  }

  function startNewChat() {
    esRef.current?.close();
    esRef.current = null;
    setMessages([]);
    setSessionId(null);
    setActiveSource(undefined);
    setIsSending(false);
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  }

  return (
    <div className="flex h-full gap-4">
      {/* Session sidebar */}
      <div className="hidden w-52 shrink-0 flex-col border-r pr-4 lg:flex">
        <div className="flex items-center justify-between pb-3">
          <span className="text-sm font-semibold">Sessions</span>
          <Button variant="ghost" size="icon" className="h-7 w-7" onClick={startNewChat}>
            <Plus className="h-4 w-4" />
          </Button>
        </div>
        <Separator className="mb-2" />
        <ScrollArea className="flex-1">
          {sessions.length === 0 ? (
            <p className="text-xs text-muted-foreground py-4 text-center">
              No sessions yet
            </p>
          ) : (
            <div className="space-y-1">
              {sessions.map((s) => (
                <button
                  key={s.session_id}
                  className={`w-full text-left rounded-md px-2 py-1.5 text-xs transition-colors ${
                    sessionId === s.session_id
                      ? "bg-accent text-accent-foreground"
                      : "hover:bg-accent/50 text-muted-foreground"
                  }`}
                  onClick={() => loadSession(s.session_id)}
                >
                  <p className="truncate font-medium flex items-center gap-1">
                    {s.source === "slack" && (
                      <Hash className="h-3 w-3 shrink-0 text-purple-500" />
                    )}
                    {s.title}
                  </p>
                  <p className="truncate text-[10px]">
                    {new Date(s.created_at).toLocaleDateString()}
                  </p>
                </button>
              ))}
            </div>
          )}
        </ScrollArea>
      </div>

      {/* Chat area */}
      <div className="flex flex-1 flex-col min-w-0">
        {messages.length === 0 ? (
          <div className="flex flex-1 items-center justify-center">
            <div className="text-center">
              <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-primary/10">
                <MessageSquare className="h-8 w-8 text-primary" />
              </div>
              <h2 className="text-lg font-semibold">Chat with Neura</h2>
              <p className="mt-1 text-sm text-muted-foreground max-w-sm">
                Ask questions, request code reviews, manage tasks, or explore
                your project. Neura has access to all connected tools.
              </p>
            </div>
          </div>
        ) : (
          <ScrollArea className="flex-1 px-2">
            <div className="space-y-4 py-4">
              {messages.map((msg) => (
                <ChatMessage
                  key={msg.id}
                  message={msg}
                  userInitials={initials}
                />
              ))}
              <div ref={scrollRef} />
            </div>
          </ScrollArea>
        )}

        {/* Input */}
        <div className="border-t pt-3">
          {activeSource === "slack" ? (
            <p className="text-xs text-muted-foreground text-center py-2">
              This is a Slack conversation. Reply in Slack to continue.
            </p>
          ) : (
            <>
              <div className="flex gap-2">
                <Textarea
                  className="min-h-[44px] max-h-32 resize-none"
                  placeholder="Message Neura..."
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={handleKeyDown}
                  rows={1}
                  disabled={isSending}
                />
                <Button
                  size="icon"
                  className="h-11 w-11 shrink-0"
                  onClick={handleSend}
                  disabled={!input.trim() || isSending}
                >
                  <Send className="h-4 w-4" />
                </Button>
              </div>
              <p className="mt-1 text-[10px] text-muted-foreground text-center">
                Neura may make mistakes. Verify important information.
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
