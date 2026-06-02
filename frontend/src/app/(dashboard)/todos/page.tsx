"use client";

import { useState } from "react";
import useSWR from "swr";
import { ListTodo, Plus } from "lucide-react";

import { useSession } from "@/lib/auth/client";
import type { Todo } from "@/lib/types";
import {
  completeTodo,
  createTodo,
  dismissTodo,
  listTodos,
  snoozeTodo,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { TodoCard } from "@/components/todos/TodoCard";

function tomorrowISO(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return d.toISOString();
}

/**
 * Web to-do list (project 016). Renders the owner's open commitments — title,
 * status, due dates, and source backlinks (deep links from
 * ``todo_sources.source_ref``) — and drives the create / complete / snooze /
 * dismiss mutations through the owner-scoped ``/api/todos`` surface. SWR
 * caches the list and ``mutate()`` refreshes after every write.
 */
export default function TodosPage() {
  const { data: session } = useSession();
  const userId = session?.user?.id;

  const { data: todos, mutate, isLoading, error } = useSWR<Todo[]>(
    userId ? ["todos", userId] : null,
    () => listTodos()
  );

  const [dialogOpen, setDialogOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newNotes, setNewNotes] = useState("");
  const [newDue, setNewDue] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  async function handleCreate() {
    if (!newTitle.trim()) return;
    setCreating(true);
    try {
      await createTodo({
        title: newTitle.trim(),
        notes: newNotes.trim() || null,
        due_at: newDue ? new Date(newDue).toISOString() : null,
      });
      setNewTitle("");
      setNewNotes("");
      setNewDue("");
      setDialogOpen(false);
      mutate();
    } catch (err) {
      console.error("Failed to create to-do:", err);
      alert("Failed to create to-do. Please try again.");
    } finally {
      setCreating(false);
    }
  }

  async function runAction(
    todo: Todo,
    action: (id: string) => Promise<unknown>
  ) {
    setBusyId(todo.id);
    try {
      await action(todo.id);
      mutate();
    } catch (err) {
      console.error("To-do action failed:", err);
      alert("Action failed. Please try again.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl p-4 sm:p-6">
      <header className="mb-6 flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <ListTodo className="size-5 text-muted-foreground" aria-hidden />
          <h1 className="text-xl font-semibold text-foreground">To-dos</h1>
        </div>
        <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
          <DialogTrigger asChild>
            <Button type="button" size="sm">
              <Plus className="mr-1 size-4" />
              New to-do
            </Button>
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>New to-do</DialogTitle>
            </DialogHeader>
            <div className="flex flex-col gap-3">
              <Input
                autoFocus
                placeholder="What needs doing?"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    handleCreate();
                  }
                }}
              />
              <Textarea
                placeholder="Notes (optional)"
                value={newNotes}
                onChange={(e) => setNewNotes(e.target.value)}
                rows={3}
              />
              <label
                htmlFor="new-todo-due-date"
                className="text-xs text-muted-foreground"
              >
                Due date (optional)
                <Input
                  id="new-todo-due-date"
                  type="date"
                  value={newDue}
                  onChange={(e) => setNewDue(e.target.value)}
                  className="mt-1"
                />
              </label>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setDialogOpen(false)}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  disabled={creating || !newTitle.trim()}
                  onClick={handleCreate}
                >
                  Add
                </Button>
              </div>
            </div>
          </DialogContent>
        </Dialog>
      </header>

      {error && (
        <p className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          Failed to load to-dos.
        </p>
      )}

      {isLoading && (
        <p className="text-sm text-muted-foreground">Loading…</p>
      )}

      {todos && todos.length === 0 && (
        <div
          data-testid="todos-empty"
          className="rounded-lg border border-dashed p-8 text-center"
        >
          <ListTodo
            className="mx-auto size-8 text-muted-foreground"
            aria-hidden
          />
          <p className="mt-2 text-sm font-medium text-foreground">
            No open to-dos
          </p>
          <p className="mt-1 text-sm text-muted-foreground">
            Commitments captured from Slack threads land here, or add one
            manually.
          </p>
        </div>
      )}

      {todos && todos.length > 0 && (
        <ul className="flex flex-col gap-3">
          {todos.map((todo, index) => (
            <li key={todo.id}>
              <TodoCard
                todo={todo}
                // Rule 5: split & stagger — each card is its own semantic chunk
                // and enters ~70ms after the previous (capped at 8 so a long
                // list doesn't crawl). The card applies this as its own
                // animation-delay so the delay rides the same feel-fade-in-up
                // keyframe; `both` fill-mode holds opacity:0 until it elapses.
                enterIndex={index}
                busy={busyId === todo.id}
                onComplete={(t) => runAction(t, completeTodo)}
                onSnooze={(t) =>
                  runAction(t, (id) => snoozeTodo(id, tomorrowISO()))
                }
                onDismiss={(t) => runAction(t, dismissTodo)}
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
