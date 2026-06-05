/**
 * Tiny self-contained toast for the Inspector's stub interactions
 * ("Save revision", "Set canonical"). The Neura repo doesn't ship
 * `sonner` yet — implementing a 60-line provider keeps the visual
 * surface honest without adding a dependency that other lenses might
 * not want.
 *
 * Usage:
 *   const { showToast } = useInspectorToast();
 *   showToast("Write-back coming in v2", "info");
 */
"use client";

import { createContext, use, useCallback, useMemo, useState } from "react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

type ToastTone = "info" | "warning" | "success";

interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
}

interface ToastContextValue {
  showToast: (message: string, tone?: ToastTone) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const TONE_STYLES: Record<ToastTone, string> = {
  info: "bg-foreground text-background",
  warning: "bg-surface-warning-foreground text-background",
  success: "bg-surface-success-foreground text-background",
};

export function InspectorToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const showToast = useCallback((message: string, tone: ToastTone = "info") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, tone }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const value = useMemo(() => ({ showToast }), [showToast]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed inset-x-0 bottom-6 z-50 flex flex-col items-center gap-2 px-4"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            data-testid="inspector-toast"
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
    </ToastContext.Provider>
  );
}

export function useInspectorToast(): ToastContextValue {
  const ctx = use(ToastContext);
  if (!ctx) {
    // Render-time fallback so components don't crash outside the provider
    // (e.g. preview routes). Logs the message instead.
    return {
      showToast: (msg) => {
        if (typeof console !== "undefined") console.info("[inspector-toast]", msg);
      },
    };
  }
  return ctx;
}
