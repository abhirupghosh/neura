"use client";

/**
 * Disclosure state that survives the virtualizer.
 *
 * The conversation list mounts a window of rows and unmounts everything more
 * than `OVERSCAN` outside it. State held INSIDE a row is therefore state the
 * reader loses by scrolling down to compare an open payload with something
 * later and scrolling back — and on a tool card that also throws away a full
 * payload they already waited for, forcing a second request.
 *
 * `expandedRewinds` and `expandedMarkers` were lifted into `ConversationView`
 * for exactly this reason; tool cards, thinking blocks, prompts and the
 * full-diff request were left behind, and they are the densest and
 * most-expanded rows in the view. This is the same lift, generalised, so a
 * new disclosure gets it by default instead of by remembering to.
 *
 * The provider is optional on purpose: a component rendered on its own (a
 * unit test, a preview) falls back to local state and behaves exactly as it
 * did before. `useState` and `useContext` are both called unconditionally, so
 * hook order never depends on whether a provider is present.
 */

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";

interface DisclosureStore {
  open: Record<string, boolean>;
  toggle: (id: string) => void;
  latch: (id: string) => void;
}

const DisclosureContext = createContext<DisclosureStore | null>(null);

export function DisclosureProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const toggle = useCallback((id: string) => {
    setOpen((current) => ({ ...current, [id]: !(current[id] ?? false) }));
  }, []);
  // One-way: a payload the reader has already asked for stays asked for.
  const latch = useCallback((id: string) => {
    setOpen((current) => (current[id] ? current : { ...current, [id]: true }));
  }, []);
  const value = useMemo<DisclosureStore>(() => ({ open, toggle, latch }), [open, toggle, latch]);
  return <DisclosureContext.Provider value={value}>{children}</DisclosureContext.Provider>;
}

/** `[isOpen, toggle]` for a two-way disclosure, keyed by a stable block id. */
export function useDisclosure(id: string): [boolean, () => void] {
  const store = useContext(DisclosureContext);
  const [local, setLocal] = useState(false);
  const toggleLocal = useCallback(() => setLocal((value) => !value), []);
  const toggleShared = useCallback(() => store?.toggle(id), [store, id]);
  if (!store) return [local, toggleLocal];
  return [store.open[id] ?? false, toggleShared];
}

/** `[isSet, set]` for a one-way request flag ("I asked for the full payload"). */
export function useLatch(id: string): [boolean, () => void] {
  const store = useContext(DisclosureContext);
  const [local, setLocal] = useState(false);
  const setLocalTrue = useCallback(() => setLocal(true), []);
  const setShared = useCallback(() => store?.latch(id), [store, id]);
  if (!store) return [local, setLocalTrue];
  return [store.open[id] ?? false, setShared];
}
