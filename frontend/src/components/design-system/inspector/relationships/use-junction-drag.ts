/**
 * Shared HTML5-native drag-to-reorder hook for the four junction lists.
 *
 * We deliberately use the *built-in* drag-and-drop API instead of
 * ``@dnd-kit/core``: the four lists are short (typically < 20 rows), all
 * editing happens inside one column, and reorder semantics are simple
 * (linear, no nested DnD, no swap-on-hover). HTML5 native costs zero
 * bytes of additional dep and lets us drive everything from
 * ``draggable=true`` + the standard ``DragEvent`` handlers, which Vitest
 * + happy-dom can simulate via plain ``new Event(...)``.
 *
 * If accessibility or touch support proves insufficient, swap this hook
 * for ``@dnd-kit/core`` — none of the consumers know the implementation.
 */
"use client";

import { useCallback, useMemo, useState } from "react";

/**
 * Options for {@link useJunctionDrag}.
 *
 * ``items``        — the current ordered list (typed by caller).
 * ``getId``        — extract a stable id from a row.
 * ``onReorder``    — called with the new ``orderedIds`` after drop.
 *                   The hook calls this *optimistically*; the caller
 *                   is responsible for swallowing the result (or
 *                   reverting on error via ``setLocal``).
 */
export interface UseJunctionDragOptions<T> {
  items: ReadonlyArray<T>;
  getId: (item: T) => string;
  onReorder: (orderedIds: string[]) => Promise<void> | void;
}

export interface JunctionDragHandlers {
  /** Props to spread on the draggable row. */
  rowProps: (id: string) => {
    draggable: boolean;
    onDragStart: (e: React.DragEvent) => void;
    onDragOver: (e: React.DragEvent) => void;
    onDrop: (e: React.DragEvent) => void;
    onDragEnd: () => void;
    "data-dragging": "true" | "false";
    "data-drag-over": "true" | "false";
  };
}

export interface UseJunctionDragReturn<T> extends JunctionDragHandlers {
  /** The (possibly optimistically-reordered) list to render. */
  ordered: T[];
  /** Override the local order — used to revert on error. */
  setLocal: (next: T[]) => void;
  /** Last id being dragged (null when nothing is). */
  draggingId: string | null;
  /** Last id being dragged-over (null when nothing is). */
  dragOverId: string | null;
}

export function useJunctionDrag<T>({
  items,
  getId,
  onReorder,
}: UseJunctionDragOptions<T>): UseJunctionDragReturn<T> {
  // We keep a local copy so the row order updates immediately on drop
  // without waiting for SWR to revalidate. We track ``items`` identity
  // alongside the local order so an upstream change (new array from SWR
  // after a successful mutation) reseats the local copy on the same
  // render — no useEffect, no ref mutation during render.
  const [state, setState] = useState<{
    source: ReadonlyArray<T>;
    ordered: T[];
  }>(() => ({ source: items, ordered: [...items] }));
  const local = state.source === items ? state.ordered : [...items];
  if (state.source !== items) {
    // Schedule a state update so subsequent renders read straight from
    // the new identity. Calling setState during render is *allowed* by
    // React when guarded against infinite loops — this is the same
    // pattern the React docs recommend for prop-derived state.
    setState({ source: items, ordered: [...items] });
  }
  const setLocalState = useCallback(
    (next: T[] | ((prev: T[]) => T[])) =>
      setState((prev) => ({
        ...prev,
        ordered: typeof next === "function" ? next(prev.ordered) : next,
      })),
    [],
  );

  const setLocal = useCallback(
    (next: T[]) => setLocalState(next),
    [setLocalState],
  );

  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragOverId, setDragOverId] = useState<string | null>(null);

  const rowProps = useMemo(() => {
    return (id: string) => ({
      draggable: true,
      onDragStart: (e: React.DragEvent) => {
        setDraggingId(id);
        // Required for Firefox — must call setData() with anything for the
        // drag to actually start.
        e.dataTransfer.effectAllowed = "move";
        try {
          e.dataTransfer.setData("text/plain", id);
        } catch {
          // happy-dom doesn't implement dataTransfer.setData — ignore.
        }
      },
      onDragOver: (e: React.DragEvent) => {
        // Allow dropping.
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        if (id !== dragOverId) setDragOverId(id);
      },
      onDrop: (e: React.DragEvent) => {
        e.preventDefault();
        const sourceId = draggingId;
        const targetId = id;
        setDraggingId(null);
        setDragOverId(null);
        if (!sourceId || sourceId === targetId) return;
        const next = [...local];
        const sourceIdx = next.findIndex((it) => getId(it) === sourceId);
        const targetIdx = next.findIndex((it) => getId(it) === targetId);
        if (sourceIdx < 0 || targetIdx < 0) return;
        const [moved] = next.splice(sourceIdx, 1);
        next.splice(targetIdx, 0, moved);
        setLocalState(next);
        const orderedIds = next.map(getId);
        // Fire-and-forget: caller revalidates / reverts.
        Promise.resolve(onReorder(orderedIds)).catch(() => {
          // On error, the caller is expected to call setLocal() with the
          // server-truthy order — we don't auto-revert here so the
          // optimistic state remains visible until the caller decides.
        });
      },
      onDragEnd: () => {
        setDraggingId(null);
        setDragOverId(null);
      },
      "data-dragging": (draggingId === id ? "true" : "false") as
        | "true"
        | "false",
      "data-drag-over": (dragOverId === id ? "true" : "false") as
        | "true"
        | "false",
    });
  }, [draggingId, dragOverId, local, getId, onReorder]);

  return {
    ordered: local,
    setLocal,
    draggingId,
    dragOverId,
    rowProps,
  };
}
