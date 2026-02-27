"use client";

import useSWR from "swr";
import Link from "next/link";
import { MessageSquare, ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { listChatSessions } from "@/lib/api";

interface BackendChatSession {
  session_id: string;
  title: string;
  created_at: string;
  message_count: number;
}

export default function ChatsPage() {
  const { data: chats } = useSWR<BackendChatSession[]>(
    "chat-sessions",
    () => listChatSessions()
  );

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <Link href="/memories">
          <Button variant="ghost" size="icon">
            <ArrowLeft className="h-4 w-4" />
          </Button>
        </Link>
        <div>
          <h1 className="text-2xl font-bold">Chat History</h1>
          <p className="text-sm text-muted-foreground">
            Conversations between you and Neura
          </p>
        </div>
      </div>

      {!chats ? (
        <div className="py-12 text-center text-muted-foreground">
          Loading chats...
        </div>
      ) : chats.length === 0 ? (
        <div className="py-12 text-center text-muted-foreground">
          <MessageSquare className="mx-auto mb-3 h-10 w-10 opacity-40" />
          <p>No conversations yet</p>
        </div>
      ) : (
        <div className="space-y-2">
          {chats.map((chat) => (
            <Link key={chat.session_id} href={`/memories/chats/${chat.session_id}`}>
              <Card className="transition-colors hover:bg-accent/50 cursor-pointer">
                <CardContent className="flex items-center gap-4 py-3">
                  <Avatar className="h-8 w-8 border-2 border-background">
                    <AvatarFallback className="text-xs bg-primary text-primary-foreground">
                      N
                    </AvatarFallback>
                  </Avatar>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-medium truncate">
                      {chat.title}
                    </p>
                    <p className="text-xs text-muted-foreground truncate">
                      {new Date(chat.created_at).toLocaleDateString()}
                    </p>
                  </div>
                  <Badge variant="secondary" className="text-xs">
                    {chat.message_count} msgs
                  </Badge>
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
