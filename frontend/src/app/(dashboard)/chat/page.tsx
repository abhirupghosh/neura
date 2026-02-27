"use client";

import { useEffect, useRef, useState } from "react";
import { useSession } from "next-auth/react";
import { MessageSquare, Plus, Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { ChatMessage } from "@/components/chat-message";
import { sendChatMessage, listChatSessions, getChatSessionMessages } from "@/lib/api";
import type { PlaygroundMessage } from "@/lib/types";

interface ChatSession {
  session_id: string;
  title: string;
  created_at: string;
  message_count: number;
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
  const scrollRef = useRef<HTMLDivElement>(null);

  // Load session list
  useEffect(() => {
    listChatSessions().then(setSessions).catch(console.error);
  }, []);

  // Auto-scroll to bottom
  useEffect(() => {
    scrollRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  async function handleSend() {
    const text = input.trim();
    if (!text || isSending) return;

    setInput("");

    // Add user message
    const userMsg: PlaygroundMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content: text,
      timestamp: new Date().toISOString(),
    };

    // Add thinking placeholder
    const thinkingMsg: PlaygroundMessage = {
      id: crypto.randomUUID(),
      role: "assistant",
      content: "",
      timestamp: new Date().toISOString(),
      isStreaming: true,
    };

    setMessages((prev) => [...prev, userMsg, thinkingMsg]);
    setIsSending(true);

    try {
      const result = await sendChatMessage({
        message: text,
        session_id: sessionId || undefined,
      });

      if (!sessionId) {
        setSessionId(result.session_id);
        // Refresh sessions list
        listChatSessions().then(setSessions).catch(console.error);
      }

      // Replace thinking placeholder with actual response
      if (result.message) {
        setMessages((prev) => [
          ...prev.slice(0, -1),
          {
            id: result.message!.id,
            role: "assistant",
            content: result.message!.content,
            timestamp: result.message!.timestamp,
            isStreaming: false,
          },
        ]);
      } else {
        // Remove the thinking placeholder when no message is returned
        setMessages((prev) => prev.slice(0, -1));
      }
    } catch (err) {
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        if (last?.role === "assistant") {
          return [
            ...prev.slice(0, -1),
            {
              ...last,
              content: `**Error:** Failed to send message. ${err}`,
              isStreaming: false,
            },
          ];
        }
        return prev;
      });
    } finally {
      setIsSending(false);
    }
  }

  async function loadSession(id: string) {
    setSessionId(id);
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
    setMessages([]);
    setSessionId(null);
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
                  <p className="truncate font-medium">{s.title}</p>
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
        </div>
      </div>
    </div>
  );
}
