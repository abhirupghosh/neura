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
  /**
   * Move the row with ``id`` by ``delta`` positions (negative = up,
   * positive = down). Used by the touch-friendly arrow buttons and
   * the Ctrl/Cmd+Arrow keyboard shortcut.
   *
   * Returns ``true`` if the move happened (i.e. wasn't a no-op clamp
   * against the list boundaries). The caller can use that to decide
   * whether to e.g. preventDefault() on the keydown event.
   */
  moveBy: (id: string, delta: number) => boolean;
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
  // Wrap in useMemo so the reference is stable: when state.source === items
  // we reuse state.ordered as-is; when items has changed we spread a new
  // array but only once per unique `items` identity, not on every render.
  const local = useMemo(
    () => (state.source === items ? state.ordered : [...items]),
    [state, items],
  );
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
  }, [draggingId, dragOverId, local, getId, onReorder, setLocalState]);

  const moveBy = useCallback(
    (id: string, delta: number): boolean => {
      if (delta === 0) return false;
      const current = state.source === items ? state.ordered : [...items];
      const fromIdx = current.findIndex((it) => getId(it) === id);
      if (fromIdx < 0) return false;
      const toIdx = fromIdx + delta;
      if (toIdx < 0 || toIdx >= current.length) return false;
      const next = [...current];
      const [moved] = next.splice(fromIdx, 1);
      next.splice(toIdx, 0, moved);
      setLocalState(next);
      const orderedIds = next.map(getId);
      Promise.resolve(onReorder(orderedIds)).catch(() => {
        // Caller is responsible for reverting via setLocal — mirror the
        // drag-drop path so toast + rollback behavior stays identical.
      });
      return true;
    },
    [state, items, getId, onReorder, setLocalState],
  );

  return {
    ordered: local,
    setLocal,
    draggingId,
    dragOverId,
    rowProps,
    moveBy,
  };
}
