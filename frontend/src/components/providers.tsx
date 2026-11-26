"use client";

import { useCallback, useSyncExternalStore } from "react";
import { Toaster } from "@/components/ui/sonner";
import "@/lib/ui-agent";

export type Theme = "light" | "dark" | "system";
type ResolvedTheme = "light" | "dark";

const STORAGE_KEY = "neura-theme";

/**
 * Theme model (see frontend/DESIGN.md). Default is light (warm ivory); `system`
 * follows the OS. The pre-paint script in layout.tsx applies the persisted
 * class before hydration so there is no flash. React reads the same store via
 * useSyncExternalStore, which handles the SSR -> client handoff without
 * effect-driven setState (and without hydration warnings).
 */
const listeners = new Set<() => void>();

function emit() {
  for (const l of listeners) l();
}

function systemPrefersDark(): boolean {
  return (
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

function resolve(theme: Theme): ResolvedTheme {
  if (theme === "system") return systemPrefersDark() ? "dark" : "light";
  return theme;
}

function applyResolved(resolved: ResolvedTheme) {
  document.documentElement.classList.toggle("dark", resolved === "dark");
}

function getStoredTheme(): Theme {
  if (typeof window === "undefined") return "light";
  const t = localStorage.getItem(STORAGE_KEY);
  return t === "dark" || t === "light" || t === "system" ? t : "light";
}

function subscribe(cb: () => void): () => void {
  listeners.add(cb);
  const mq =
    typeof window !== "undefined"
      ? window.matchMedia("(prefers-color-scheme: dark)")
      : null;
  // While in `system` mode, an OS change must re-resolve the applied class.
  const onSystem = () => {
    if (getStoredTheme() === "system") applyResolved(resolve("system"));
    cb();
  };
  // Cross-tab sync.
  const onStorage = (e: StorageEvent) => {
    if (e.key === STORAGE_KEY) {
      applyResolved(resolve(getStoredTheme()));
      cb();
    }
  };
  mq?.addEventListener("change", onSystem);
  if (typeof window !== "undefined") window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(cb);
    mq?.removeEventListener("change", onSystem);
    if (typeof window !== "undefined")
      window.removeEventListener("storage", onStorage);
  };
}

export function useTheme(): {
  theme: Theme;
  resolvedTheme: ResolvedTheme;
  setTheme: (theme: Theme) => void;
} {
  const theme = useSyncExternalStore(
    subscribe,
    getStoredTheme,
    (): Theme => "light",
  );
  const setTheme = useCallback((next: Theme) => {
    localStorage.setItem(STORAGE_KEY, next);
    applyResolved(resolve(next));
    emit();
  }, []);
  return { theme, resolvedTheme: resolve(theme), setTheme };
}

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <>
      {children}
      <Toaster position="bottom-right" richColors closeButton />
    </>
  );
}
