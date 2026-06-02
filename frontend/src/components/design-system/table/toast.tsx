"use client";

import * as React from "react";

interface ToastState {
  id: number;
  msg: string;
}

interface ToastContextValue {
  show: (msg: string) => void;
}

const ToastContext = React.createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = React.useState<ToastState[]>([]);
  const idRef = React.useRef(0);

	  const show = React.useCallback((msg: string) => {
	    idRef.current += 1;
	    const id = idRef.current;
	    setToasts((prev) => [...prev, { id, msg }]);
	    setTimeout(() => {
	      setToasts((prev) => prev.filter((t) => t.id !== id));
	    }, 3200);
	  }, []);
	  const value = React.useMemo(() => ({ show }), [show]);

	  return (
	    <ToastContext.Provider value={value}>
	      {children}
	      <output
	        className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2"
	        aria-live="polite"
	      >
	        {toasts.map((t) => (
	          <span
	            key={t.id}
	            className="pointer-events-auto rounded-md border bg-popover px-3 py-2 text-sm text-popover-foreground shadow-md"
	            data-testid="table-toast"
          >
            {t.msg}
	          </span>
	        ))}
	      </output>
	    </ToastContext.Provider>
	  );
	}

export function useToast(): ToastContextValue {
	  const ctx = React.use(ToastContext);
  if (!ctx) {
    return {
      show: (msg) => {
        if (typeof window !== "undefined") {
          console.info("[toast]", msg);
        }
      },
    };
  }
  return ctx;
}
