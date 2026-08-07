"use client";

import { useReducer, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { authClient } from "@/lib/auth/client";
import {
  BrandPaperGarden,
  BrandPaperGardenMobile,
  LoginFlowerStage,
} from "@/components/brand/brand-flower";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

/** Tailwind `sm` (640px) — only one garden mounts so engines get real layout. */
const SM_QUERY = "(min-width: 640px)";
function subscribeSm(cb: () => void) {
  if (typeof window === "undefined" || !window.matchMedia) return () => {};
  const mql = window.matchMedia(SM_QUERY);
  mql.addEventListener("change", cb);
  return () => mql.removeEventListener("change", cb);
}
function useIsDesktopSm(): boolean {
  return useSyncExternalStore(
    subscribeSm,
    () => window.matchMedia(SM_QUERY).matches,
    () => true, // SSR: prefer desktop garden to avoid empty mobile flash
  );
}

type AuthMode = "magic-link" | "password";

interface LoginFormState {
  email: string;
  password: string;
  error: string;
  loading: boolean;
  magicLinkSent: boolean;
  mode: AuthMode;
}

type LoginFormAction =
  | { type: "email"; value: string }
  | { type: "password"; value: string }
  | { type: "mode"; value: AuthMode }
  | { type: "submit-start" }
  | { type: "submit-error"; message: string }
  | { type: "magic-link-sent" }
  | { type: "submit-success" }
  | { type: "reset-magic-link" };

const INITIAL_LOGIN_FORM_STATE: LoginFormState = {
  email: "",
  password: "",
  error: "",
  loading: false,
  magicLinkSent: false,
  mode: "magic-link",
};

function loginFormReducer(
  state: LoginFormState,
  action: LoginFormAction,
): LoginFormState {
  switch (action.type) {
    case "email":
      return { ...state, email: action.value };
    case "password":
      return { ...state, password: action.value };
    case "mode":
      return { ...state, mode: action.value, error: "" };
    case "submit-start":
      return { ...state, loading: true, error: "" };
    case "submit-error":
      return { ...state, loading: false, error: action.message };
    case "magic-link-sent":
      return { ...state, loading: false, magicLinkSent: true };
    case "submit-success":
      return { ...state, loading: false };
    case "reset-magic-link":
      return { ...state, magicLinkSent: false, email: "" };
  }
}

export default function LoginClient() {
  const router = useRouter();
  const isDesktop = useIsDesktopSm();
  const [form, dispatchForm] = useReducer(
    loginFormReducer,
    INITIAL_LOGIN_FORM_STATE,
  );
  const { email, password, error, loading, magicLinkSent, mode } = form;

  async function handleMagicLink(e: React.FormEvent) {
    e.preventDefault();
    dispatchForm({ type: "submit-start" });

    const { error: err } = await authClient.signIn.magicLink({
      email,
      callbackURL: new URL("/projects", window.location.origin).toString(),
    });

    if (err) {
      dispatchForm({
        type: "submit-error",
        message: err.message || "Failed to send magic link",
      });
    } else {
      dispatchForm({ type: "magic-link-sent" });
    }
  }

  async function handlePassword(e: React.FormEvent) {
    e.preventDefault();
    dispatchForm({ type: "submit-start" });

    const { error: err } = await authClient.signIn.email({
      email,
      password,
    });

    if (err) {
      dispatchForm({ type: "submit-error", message: "Invalid email or password" });
    } else {
      dispatchForm({ type: "submit-success" });
      router.push("/projects");
      router.refresh();
    }
  }

  return (
    <div className="relative flex min-h-dvh w-full flex-col bg-bg-surface text-text-primary sm:h-dvh sm:flex-row">
      {/* Free-roam flowers — full viewport canvas, handles only take input */}
      <LoginFlowerStage />

      {/* LEFT — plain auth form (under flowers; still clickable) */}
      <aside className="relative z-10 flex w-full shrink-0 flex-col border-border-default bg-bg-surface sm:max-w-[440px] sm:border-r">
        <header className="flex items-center justify-between px-6 pt-6">
          <span className="flex items-center gap-2 text-caption uppercase tracking-[0.14em] text-text-tertiary">
            <span className="inline-block size-1.5 animate-pulse rounded-full bg-tone-success-text" />
            neura · auth
          </span>
          <span className="text-caption text-text-tertiary">v0.4</span>
        </header>

        <div className="flex flex-1 flex-col justify-center px-8 sm:px-10">
          <div className="mb-8">
            <div className="font-heading text-display tracking-tight text-text-primary">
              neura
            </div>
            <div className="mt-2 text-caption uppercase tracking-[0.18em] text-text-tertiary">
              deployment plane
            </div>
          </div>

          {magicLinkSent ? (
            <MagicLinkSent
              email={email}
              onReset={() => dispatchForm({ type: "reset-magic-link" })}
            />
          ) : mode === "magic-link" ? (
            <form onSubmit={handleMagicLink} className="flex flex-col gap-4">
              <div className="space-y-2">
                <Label htmlFor="email">Work email</Label>
                <Input
                  id="email"
                  type="email"
                  placeholder="you@abhirupghosh.com"
                  value={email}
                  onChange={(e) =>
                    dispatchForm({ type: "email", value: e.target.value })
                  }
                  autoFocus
                  autoComplete="email"
                  required
                />
              </div>
              {error ? <FormError message={error} /> : null}
              <Button type="submit" disabled={loading} className="w-full">
                {loading ? "Sending link…" : "Sign in with magic link"}
              </Button>
              <button
                type="button"
                onClick={() => dispatchForm({ type: "mode", value: "password" })}
                className="self-start text-body-sm text-text-secondary underline-offset-4 hover:text-text-primary hover:underline"
              >
                Use password instead
              </button>
            </form>
          ) : (
            <form onSubmit={handlePassword} className="flex flex-col gap-4">
              <div className="space-y-2">
                <Label htmlFor="email-pw">Work email</Label>
                <Input
                  id="email-pw"
                  type="email"
                  placeholder="you@abhirupghosh.com"
                  value={email}
                  onChange={(e) =>
                    dispatchForm({ type: "email", value: e.target.value })
                  }
                  autoFocus
                  autoComplete="email"
                  required
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="password">Password</Label>
                <Input
                  id="password"
                  type="password"
                  placeholder="••••••••"
                  value={password}
                  onChange={(e) =>
                    dispatchForm({ type: "password", value: e.target.value })
                  }
                  autoComplete="current-password"
                  required
                />
              </div>
              {error ? <FormError message={error} /> : null}
              <Button type="submit" disabled={loading} className="w-full">
                {loading ? "Signing in…" : "Sign in"}
              </Button>
              <button
                type="button"
                onClick={() =>
                  dispatchForm({ type: "mode", value: "magic-link" })
                }
                className="self-start text-body-sm text-text-secondary underline-offset-4 hover:text-text-primary hover:underline"
              >
                Use magic link instead
              </button>
            </form>
          )}
        </div>

        <footer className="border-t border-border-default px-6 py-4 text-caption uppercase tracking-[0.14em] text-text-tertiary">
          <div className="flex items-center justify-between">
            <span>@abhirupghosh.com only</span>
            <span className="flex items-center gap-1.5">
              <span className="inline-block size-1 rounded-full bg-tone-success-text/70" />
              tls 1.3
            </span>
          </div>
        </footer>
      </aside>

      {/* Paper panel + copy (flowers paint in LoginFlowerStage above) */}
      {isDesktop ? (
        <div className="relative z-0 flex min-h-0 min-w-0 flex-1 flex-col">
          <BrandPaperGarden />
        </div>
      ) : (
        <div className="relative z-0 flex min-h-0 flex-col">
          <BrandPaperGardenMobile />
        </div>
      )}
    </div>
  );
}

function FormError({ message }: { message: string }) {
  return (
    <div
      className={cn(
        "rounded-md border border-tone-danger-text/30 bg-tone-danger-bg px-3 py-2",
        "text-body-sm text-tone-danger-text",
      )}
      role="alert"
    >
      {message}
    </div>
  );
}

function MagicLinkSent({
  email,
  onReset,
}: {
  email: string;
  onReset: () => void;
}) {
  return (
    <div className="flex flex-col gap-4">
      <div className="rounded-lg border border-tone-success-text/25 bg-tone-success-bg px-4 py-4">
        <div className="text-body font-medium text-tone-success-text">
          Magic link sent
        </div>
        <p className="mt-1 text-body-sm text-text-secondary">
          Check <span className="font-medium text-text-primary">{email}</span>.
          Link expires in 10 minutes.
        </p>
      </div>
      <button
        type="button"
        onClick={onReset}
        className="self-start text-body-sm text-text-secondary underline-offset-4 hover:text-text-primary hover:underline"
      >
        Use a different email
      </button>
    </div>
  );
}
