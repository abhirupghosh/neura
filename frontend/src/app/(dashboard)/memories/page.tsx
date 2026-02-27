"use client";

import { useState } from "react";
import useSWR from "swr";
import { useSession } from "next-auth/react";
import Link from "next/link";
import { Brain, MessageSquare, Plus, Search, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { readMemory, writeMemory, deleteMemory } from "@/lib/api";
import type { MemoryEntry } from "@/lib/types";

export default function MemoriesPage() {
  const { data: session } = useSession();
  const userId = (session?.user as Record<string, unknown>)?.id as string;
  const [search, setSearch] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [newKey, setNewKey] = useState("");
  const [newValue, setNewValue] = useState("");

  const { data: memories, mutate } = useSWR<MemoryEntry[]>(
    userId ? ["memories", userId] : null,
    () => readMemory(userId)
  );

  const filtered = memories?.filter(
    (m) =>
      m.key.toLowerCase().includes(search.toLowerCase()) ||
      m.value.toLowerCase().includes(search.toLowerCase())
  );

  async function handleCreate() {
    if (!newKey.trim() || !userId) return;
    try {
      await writeMemory({ key: newKey, value: newValue, namespace: userId });
      setNewKey("");
      setNewValue("");
      setDialogOpen(false);
      mutate();
    } catch (err) {
      console.error("Failed to save memory:", err);
      alert("Failed to save memory. Please try again.");
    }
  }

  async function handleDelete(key: string) {
    if (!userId) return;
    try {
      await deleteMemory(userId, key);
      mutate();
    } catch (err) {
      console.error("Failed to delete memory:", err);
      alert("Failed to delete memory. Please try again.");
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold">Memories</h1>
          <p className="text-sm text-muted-foreground">
            Your personal context that Neura remembers
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link href="/memories/chats">
            <Button variant="outline" size="sm">
              <MessageSquare className="mr-2 h-4 w-4" />
              Chat History
            </Button>
          </Link>
          <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
            <DialogTrigger asChild>
              <Button size="sm">
                <Plus className="mr-2 h-4 w-4" />
                Add Memory
              </Button>
            </DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Add Memory</DialogTitle>
              </DialogHeader>
              <div className="space-y-4">
                <Input
                  placeholder="Key (e.g. preferred_language)"
                  value={newKey}
                  onChange={(e) => setNewKey(e.target.value)}
                />
                <Textarea
                  placeholder="Value"
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  rows={4}
                />
                <Button onClick={handleCreate} className="w-full">
                  Save
                </Button>
              </div>
            </DialogContent>
          </Dialog>
        </div>
      </div>

      <div className="relative">
        <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          className="pl-10"
          placeholder="Search memories..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {!memories ? (
        <div className="py-12 text-center text-muted-foreground">
          Loading memories...
        </div>
      ) : filtered?.length === 0 ? (
        <div className="py-12 text-center text-muted-foreground">
          <Brain className="mx-auto mb-3 h-10 w-10 opacity-40" />
          <p>No memories yet</p>
          <p className="text-xs mt-1">
            Neura learns about you as you interact
          </p>
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filtered?.map((mem) => (
            <Card key={mem.key} className="group relative">
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center justify-between text-sm font-mono">
                  {mem.key}
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6 opacity-0 group-hover:opacity-100 transition-opacity"
                    onClick={() => handleDelete(mem.key)}
                  >
                    <Trash2 className="h-3 w-3" />
                  </Button>
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-sm text-muted-foreground line-clamp-3">
                  {mem.value}
                </p>
                <div className="mt-2">
                  <Badge variant="secondary" className="text-xs">
                    {new Date(mem.created_at).toLocaleDateString()}
                  </Badge>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
