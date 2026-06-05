"use client";

/**
 * Tiny self-contained toast surface for the PR Companion writer flows
 * (Phase 7b). The frontend doesn't ship a global toast library (sonner /
 * radix toast aren't installed), and other features have rolled their
 * own — see `components/design-system/inspector/toast.tsx`. We mirror
 * that pattern here, scoped to the diff view and the conversation
 * panel.
 *
 * Exports a `usePrWriteToastBus` hook that returns a `{notify, toasts}`
 * pair. The caller passes `notify` into `PRWriteProvider.value.notify`
 * and renders `<PrWriteToasts toasts={toasts}/>` somewhere in its tree.
 */

import { useCallback, useState } from "react";

import { cn } from "@/lib/utils";

import type { PRWriteToast, PRWriteToastTone } from "./pr-write-context";

interface ToastItem extends PRWriteToast {
  id: number;
}

const TONE_STYLES: Record<PRWriteToastTone, string> = {
  info: "bg-foreground text-background",
  success: "bg-surface-success-foreground text-surface-success",
  warning: "bg-surface-warning-foreground text-surface-warning",
  error: "bg-destructive text-destructive-foreground",
};

const TIMEOUTS: Record<PRWriteToastTone, number> = {
  // Success and info are quick; warning/error stick a beat longer so the
  // user has time to read why the action didn't go through.
  info: 3_000,
  success: 3_000,
  warning: 5_000,
  error: 6_000,
};

export function usePrWriteToastBus(): {
  notify: (toast: PRWriteToast) => void;
  toasts: ToastItem[];
} {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const notify = useCallback((toast: PRWriteToast) => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { ...toast, id }]);
    const ttl = TIMEOUTS[toast.tone] ?? 3_000;
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, ttl);
  }, []);

  return { notify, toasts };
}

export function PrWriteToasts({ toasts }: { toasts: ToastItem[] }) {
  if (toasts.length === 0) return null;
  return (
    <div
      aria-live="polite"
      data-testid="pr-write-toasts"
      className="pointer-events-none fixed inset-x-0 bottom-6 z-50 flex flex-col items-center gap-2 px-4"
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          data-testid={`pr-write-toast-${t.tone}`}
          className={cn(
            "pointer-events-auto max-w-md rounded-md px-4 py-2.5 text-sm shadow-lg ring-1 ring-black/10",
            "animate-in fade-in-0 slide-in-from-bottom-2",
            TONE_STYLES[t.tone],
          )}
        >
          {t.message}
        </div>
      ))}
    </div>
  );
}
