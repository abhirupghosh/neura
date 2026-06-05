"use client";

import { useReducer, useState } from "react";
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
import { EmptyState } from "@/components/ui/empty-state";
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

// --- create-dialog state machine ---

interface CreateDialogState {
  open: boolean;
  title: string;
  notes: string;
  due: string;
  creating: boolean;
}

type CreateDialogAction =
  | { type: "open" }
  | { type: "close" }
  | { type: "set_title"; value: string }
  | { type: "set_notes"; value: string }
  | { type: "set_due"; value: string }
  | { type: "submit_start" }
  | { type: "submit_done" }
  | { type: "submit_error" };

const initialCreateDialog: CreateDialogState = {
  open: false,
  title: "",
  notes: "",
  due: "",
  creating: false,
};

function createDialogReducer(
  state: CreateDialogState,
  action: CreateDialogAction
): CreateDialogState {
  switch (action.type) {
    case "open":
      return { ...state, open: true };
    case "close":
      return { ...state, open: false };
    case "set_title":
      return { ...state, title: action.value };
    case "set_notes":
      return { ...state, notes: action.value };
    case "set_due":
      return { ...state, due: action.value };
    case "submit_start":
      return { ...state, creating: true };
    case "submit_done":
      return { ...initialCreateDialog };
    case "submit_error":
      return { ...state, creating: false };
    default:
      return state;
  }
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

  const [dialog, dispatch] = useReducer(createDialogReducer, initialCreateDialog);
  const [busyId, setBusyId] = useState<string | null>(null);

  async function handleCreate() {
    if (!dialog.title.trim()) return;
    dispatch({ type: "submit_start" });
    try {
      await createTodo({
        title: dialog.title.trim(),
        notes: dialog.notes.trim() || null,
        due_at: dialog.due ? new Date(dialog.due).toISOString() : null,
      });
      dispatch({ type: "submit_done" });
      mutate();
    } catch (err) {
      console.error("Failed to create to-do:", err);
      dispatch({ type: "submit_error" });
      alert("Failed to create to-do. Please try again.");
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
    <div className="space-y-6">
      <header className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <ListTodo className="size-5 text-muted-foreground" aria-hidden />
          <h1 className="text-xl font-semibold text-foreground">To-dos</h1>
        </div>
        <Dialog open={dialog.open} onOpenChange={(open) => dispatch({ type: open ? "open" : "close" })}>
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
                value={dialog.title}
                onChange={(e) => dispatch({ type: "set_title", value: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    handleCreate();
                  }
                }}
              />
              <Textarea
                placeholder="Notes (optional)"
                value={dialog.notes}
                onChange={(e) => dispatch({ type: "set_notes", value: e.target.value })}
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
                  value={dialog.due}
                  onChange={(e) => dispatch({ type: "set_due", value: e.target.value })}
                  className="mt-1"
                />
              </label>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => dispatch({ type: "close" })}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  disabled={dialog.creating || !dialog.title.trim()}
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
        <EmptyState
          data-testid="todos-empty"
          icon={ListTodo}
          title="No open to-dos"
          description="Commitments captured from Slack threads land here, or add one manually."
        />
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
