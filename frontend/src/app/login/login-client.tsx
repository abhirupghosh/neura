"use client";

import { useReducer } from "react";
import { useRouter } from "next/navigation";
import { authClient } from "@/lib/auth/client";
import {
  BrandFlower,
  BrandFlowerStage,
  BrandPaperPanel,
} from "@/components/brand/brand-flower";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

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
    <div className="flex min-h-dvh w-full flex-col bg-bg-canvas text-text-primary sm:h-dvh sm:flex-row">
      {/* Brand panel — website lattice flowers on paper */}
      <div className="hidden min-w-0 flex-1 sm:flex">
        <BrandPaperPanel>
          <BrandFlowerStage />
          <div className="max-w-sm text-center">
            <p className="font-heading text-h4 tracking-tight text-[#2c2c2c]">
              Customer intelligence that gets work done
            </p>
            <p className="mt-2 text-body-sm text-[#2c2c2c]/70">
              Engineering cycles, pipelines, and agent proof — one place for
              Neura.
            </p>
          </div>
        </BrandPaperPanel>
      </div>

      {/* Auth form — platform greyscale */}
      <aside className="relative flex w-full shrink-0 flex-col border-border-default bg-bg-surface sm:max-w-[440px] sm:border-l">
        <header className="flex items-center justify-between px-6 pt-6">
          <span className="flex items-center gap-2 text-caption uppercase tracking-[0.14em] text-text-tertiary">
            <span className="inline-block size-1.5 animate-pulse rounded-full bg-tone-success-text" />
            neura · auth
          </span>
          <span className="text-caption text-text-tertiary">v0.4</span>
        </header>

        {/* Mobile: full fun strip (desktop brand panel is hidden) */}
        <div className="flex flex-col items-center gap-2 border-b border-border-default bg-[#f5f5f5] px-6 py-7 sm:hidden">
          <BrandFlower size="md" variant="pink" />
          <BrandFlower size="sm" variant="all" className="max-w-[280px]" />
        </div>

        <div className="flex flex-1 flex-col justify-center px-8 sm:px-10">
          <div className="mb-8">
            {/* Desktop form accent — little pink bloom next to the wordmark */}
            <div className="mb-4 hidden sm:block">
              <BrandFlower size="md" variant="pink" className="w-[112px]" />
            </div>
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
