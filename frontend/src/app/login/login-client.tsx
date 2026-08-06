"use client";

import {
  memo,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useRouter } from "next/navigation";
import { authClient } from "@/lib/auth/client";

type AuthMode = "magic-link" | "password";

type LogStatus = "ok" | "wait" | "warn" | "err";

type LogLine = {
  id: number;
  ts: string;
  status: LogStatus;
  svc: string;
  msg: string;
};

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

const STATUS_COLOR: Record<LogStatus, string> = {
  ok: "text-emerald-400/90",
  wait: "text-amber-300/90",
  warn: "text-amber-400/90",
  err: "text-rose-400/90",
};

const STATUS_LABEL: Record<LogStatus, string> = {
  ok: "[ok]  ",
  wait: "[wait]",
  warn: "[warn]",
  err: "[err] ",
};

function fmtTs(epochMs: number): string {
  const d = new Date(epochMs);
  const pad = (n: number, w = 2) => String(n).padStart(w, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

const BOOT_SEED: Omit<LogLine, "id" | "ts">[] = [
  { status: "ok", svc: "systemd", msg: "v258.7 booting (neura-os)" },
  { status: "ok", svc: "kernel", msg: "6.6.15-neura x86_64" },
  { status: "ok", svc: "networkd", msg: "online (eth0: 10.42.0.12/24)" },
  { status: "ok", svc: "resolvconf", msg: "nameservers: 10.42.0.2" },
  { status: "ok", svc: "time-sync", msg: "chrony synchronized (24.3μs)" },
  { status: "ok", svc: "postgres", msg: "16.2 ready on 5432" },
  { status: "ok", svc: "redis", msg: "online (v7.2.4)" },
  { status: "ok", svc: "nats", msg: "connected to nats://127.0.0.1:4222" },
  { status: "ok", svc: "minio", msg: "object store ready (9000)" },
  { status: "ok", svc: "clickhouse", msg: "24.1.2.5 ready" },
  { status: "ok", svc: "migrate", msg: "database schema up to date" },
  { status: "ok", svc: "authd", msg: "http server listening on :8080" },
  { status: "ok", svc: "sessions", msg: "store connected" },
  { status: "ok", svc: "mcp.server", msg: "transport initialized" },
  { status: "ok", svc: "mcp.linear", msg: "connected" },
  { status: "ok", svc: "mcp.greptile", msg: "connected" },
  { status: "ok", svc: "github.app", msg: "ready (installation 8473921)" },
  { status: "ok", svc: "slack.bot", msg: "subscribed to events" },
  { status: "ok", svc: "sentry", msg: "dsn configured" },
  { status: "ok", svc: "feature-flags", msg: "loaded 42 flags" },
  { status: "ok", svc: "rate-limiter", msg: "token bucket ready" },
  { status: "ok", svc: "audit", msg: "log pipeline online" },
  { status: "wait", svc: "oidc", msg: "discovery (https://idp.neura.dev)" },
  { status: "wait", svc: "smtp", msg: "provider credentials" },
  { status: "wait", svc: "stripe", msg: "webhook signing secret" },
  { status: "wait", svc: "license", msg: "validation" },
  { status: "wait", svc: "worker", msg: "scaling metrics" },
  { status: "ok", svc: "system", msg: "all core services nominal" },
  { status: "ok", svc: "neura", msg: "ready." },
  { status: "wait", svc: "auth", msg: "awaiting credentials..." },
];

const HEARTBEATS: Omit<LogLine, "id" | "ts">[] = [
  { status: "ok", svc: "heartbeat", msg: "redis: 12 conns · cpu 11% · mem 1.2G" },
  { status: "ok", svc: "agent.gh", msg: "webhook delivered in 47ms (200)" },
  { status: "ok", svc: "slack.bot", msg: "event handled · channel C0KX9 · 22ms" },
  { status: "ok", svc: "mcp.linear", msg: "list_issues → 18 items (84ms)" },
  { status: "ok", svc: "agent.cli", msg: "session #4b2a closed · 3.2s" },
  { status: "ok", svc: "scheduler", msg: "tick · queue depth 0" },
  { status: "ok", svc: "flows.pr", msg: "review #76 scored 4/5" },
  { status: "ok", svc: "mcp.greptile", msg: "review fetched · pr 76 · 312ms" },
  { status: "ok", svc: "tools", msg: "shell.exec ok · 28ms" },
  { status: "ok", svc: "memory", msg: "chat store flushed · 14 records" },
  { status: "ok", svc: "agent.gh", msg: "issue_comment.created · 19ms" },
  { status: "ok", svc: "heartbeat", msg: "redis: 12 conns · cpu 9% · mem 1.2G" },
  { status: "ok", svc: "flows.task", msg: "task NEURA-419 dispatched" },
  { status: "ok", svc: "skills", msg: "loaded 6 skills (workflow, docs, ...)" },
  { status: "ok", svc: "browser", msg: "ephemeral session opened · ctx=1" },
];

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
    <div className="min-h-dvh w-full overflow-hidden bg-[#08090b] text-zinc-200 font-mono antialiased flex flex-col sm:h-dvh sm:flex-row">
      <div className="hidden min-w-0 flex-1 sm:flex">
        <BootLog focused={loading} />
      </div>
      <aside className="relative flex w-full shrink-0 flex-col border-white/10 sm:max-w-[440px] sm:border-l">
        <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-emerald-400/40 to-transparent" />
        <header className="flex items-center justify-between px-6 pt-6 text-[11px] uppercase tracking-[0.18em] text-zinc-500">
          <span className="flex items-center gap-2">
            <span className="inline-block size-1.5 animate-pulse rounded-full bg-emerald-400" />
            <span>neura · auth</span>
          </span>
          <span>v0.3.1</span>
        </header>

        <div className="flex flex-1 flex-col justify-center px-10">
          <div className="mb-10">
            <div className="font-sans text-5xl font-light tracking-tight text-zinc-100">
              neura
            </div>
            <div className="mt-2 text-[11px] uppercase tracking-[0.22em] text-zinc-500">
              multi-source agent platform
            </div>
          </div>

          {magicLinkSent ? (
            <MagicLinkSent
              email={email}
              onReset={() => {
                dispatchForm({ type: "reset-magic-link" });
              }}
            />
          ) : mode === "magic-link" ? (
            <form onSubmit={handleMagicLink} className="flex flex-col gap-3">
              <TerminalInput
                type="email"
                placeholder="you@abhirupghosh.com"
                value={email}
                onChange={(v) => dispatchForm({ type: "email", value: v })}
                icon="@"
                autoFocus
              />
              {error && <FormError message={error} />}
              <PrimaryButton loading={loading} label="Sign in" loadingLabel="Sending link…" />
              <SecondaryLink
                onClick={() => {
                  dispatchForm({ type: "mode", value: "password" });
                }}
                label="use password instead"
              />
            </form>
          ) : (
            <form onSubmit={handlePassword} className="flex flex-col gap-3">
              <TerminalInput
                type="email"
                placeholder="you@abhirupghosh.com"
                value={email}
                onChange={(v) => dispatchForm({ type: "email", value: v })}
                icon="@"
                autoFocus
              />
              <TerminalInput
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(v) => dispatchForm({ type: "password", value: v })}
                icon="*"
              />
              {error && <FormError message={error} />}
              <PrimaryButton loading={loading} label="Sign in" loadingLabel="Signing in…" />
              <SecondaryLink
                onClick={() => {
                  dispatchForm({ type: "mode", value: "magic-link" });
                }}
                label="use magic link instead"
              />
            </form>
          )}
        </div>

        <footer className="border-t border-white/5 px-6 py-4 text-[10.5px] uppercase tracking-[0.18em] text-zinc-600">
          <div className="flex items-center justify-between">
            <span>@abhirupghosh.com only</span>
            <span className="flex items-center gap-1.5">
              <span className="inline-block size-1 rounded-full bg-emerald-400/70" />
              <span>tls 1.3</span>
            </span>
          </div>
        </footer>
      </aside>
    </div>
  );
}

let clockSnapshot = 0;
function subscribeClock(notify: () => void): () => void {
  clockSnapshot = Date.now();
  const id = setInterval(() => {
    clockSnapshot = Date.now();
    notify();
  }, 250);
  return () => clearInterval(id);
}
function getClockSnapshot(): number {
  return clockSnapshot;
}
function getServerClockSnapshot(): number {
  return 0;
}

function BootLog({ focused }: { focused: boolean }) {
  const [lines, setLines] = useState<LogLine[]>(() => []);
  const now = useSyncExternalStore(subscribeClock, getClockSnapshot, getServerClockSnapshot);
  const nowText = now ? fmtTs(now) : "";
  const containerRef = useRef<HTMLDivElement>(null);
  const idRef = useRef(0);
  const epochRef = useRef(0);

  const pushLine = useEffectEvent(
    (seed: Omit<LogLine, "id" | "ts">, opts?: { atTime?: number; stepMs?: number }) => {
    if (opts?.atTime != null) {
      epochRef.current = opts.atTime;
    } else {
      const step = opts?.stepMs ?? 11;
      epochRef.current += step + Math.floor(Math.random() * 6);
    }
    idRef.current += 1;
    const next: LogLine = { ...seed, id: idRef.current, ts: fmtTs(epochRef.current) };
    setLines((prev) => {
      const merged = [...prev, next];
      return merged.length > 220 ? merged.slice(merged.length - 220) : merged;
    });
  });

  useEffect(() => {
    let cancelled = false;
    let timeoutId: ReturnType<typeof setTimeout> | undefined;

    epochRef.current = Date.now();

    const stream = (i: number) => {
      if (cancelled || i >= BOOT_SEED.length) return;
      pushLine(BOOT_SEED[i]);
      const delay = i < 4 ? 40 : i < 12 ? 28 : i < 22 ? 36 : 70;
      timeoutId = setTimeout(() => stream(i + 1), delay);
    };

    stream(0);
    return () => {
      cancelled = true;
      if (timeoutId) clearTimeout(timeoutId);
    };
  }, []);

  const bootComplete = lines.length >= BOOT_SEED.length;

  useEffect(() => {
    if (!bootComplete) return;
    let cancelled = false;

    const tick = () => {
      if (cancelled) return;
      const pick = HEARTBEATS[Math.floor(Math.random() * HEARTBEATS.length)];
      pushLine(pick, { atTime: Date.now() });
      const next = 1400 + Math.floor(Math.random() * 2200);
      timeoutId = setTimeout(tick, next);
    };

    let timeoutId: ReturnType<typeof setTimeout> = setTimeout(tick, 1200);
    return () => {
      cancelled = true;
      clearTimeout(timeoutId);
    };
  }, [bootComplete]);

  useLayoutEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [lines]);

  const longestSvc = useMemo(() => {
    let max = 4;
    for (const l of BOOT_SEED) if (l.svc.length > max) max = l.svc.length;
    for (const l of HEARTBEATS) if (l.svc.length > max) max = l.svc.length;
    return max;
  }, []);

  return (
    <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.06]"
        style={{
          backgroundImage:
            "repeating-linear-gradient(0deg, rgba(255,255,255,0.6) 0px, rgba(255,255,255,0.6) 1px, transparent 1px, transparent 3px)",
        }}
        aria-hidden
      />
      <div className="flex items-center justify-between border-b border-white/5 px-5 py-3 text-[11px] uppercase tracking-[0.18em] text-zinc-500">
        <div className="flex items-center gap-3">
          <span className="flex items-center gap-1.5">
            <span className="inline-block size-2 rounded-full bg-rose-500/70" />
            <span className="inline-block size-2 rounded-full bg-amber-400/70" />
            <span className="inline-block size-2 rounded-full bg-emerald-400/80" />
          </span>
          <span className="text-zinc-400">tail -f /var/log/neura/auth.log</span>
        </div>
        <span className={focused ? "text-emerald-400/80" : "text-zinc-500"}>
          {focused ? "● streaming" : "● live"}
        </span>
      </div>

      <div
        ref={containerRef}
        className="relative flex-1 overflow-hidden px-5 py-4 text-[12.5px] leading-[1.55] tracking-tight"
      >
        <div className="flex flex-col">
          {lines.map((line) => (
            <LogRow key={line.id} line={line} padSvc={longestSvc} />
          ))}
          <div className="flex items-baseline gap-3 whitespace-pre text-zinc-500">
            <span suppressHydrationWarning className="text-zinc-600">
              {nowText}
            </span>
            <span className="inline-block h-[0.95em] w-[0.55em] translate-y-[0.15em] animate-[blink_1s_steps(2,end)_infinite] bg-emerald-400/80" />
          </div>
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-white/5 px-5 py-2.5 text-[10.5px] uppercase tracking-[0.18em] text-zinc-600">
        <span>region: us-east-1 · pod: neura-auth-6f9bd</span>
        <span>{lines.length.toString().padStart(4, "0")} lines</span>
      </div>
    </div>
  );
}

const LogRow = memo(function LogRow({ line, padSvc }: { line: LogLine; padSvc: number }) {
  const pulse = line.status === "wait" ? "animate-pulse" : "";
  return (
    <div className="flex items-baseline gap-3 whitespace-pre text-zinc-300">
      <span className="text-zinc-600">{line.ts}</span>
      <span className={`${STATUS_COLOR[line.status]} ${pulse}`}>{STATUS_LABEL[line.status]}</span>
      <span className="text-zinc-400">{line.svc.padEnd(padSvc, " ")}</span>
      <span className="text-zinc-300">{line.msg}</span>
    </div>
  );
});

function TerminalInput({
  type,
  placeholder,
  value,
  onChange,
  icon,
  autoFocus,
}: {
  type: "email" | "password";
  placeholder: string;
  value: string;
  onChange: (v: string) => void;
  icon: string;
  autoFocus?: boolean;
}) {
  return (
    <label className="group flex items-center gap-3 border-b border-zinc-700/80 px-1 py-2.5 transition-colors focus-within:border-emerald-400/80">
      <span className="font-mono text-sm text-zinc-500 group-focus-within:text-emerald-400/90">
        {icon}
      </span>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        autoFocus={autoFocus}
        autoComplete={type === "email" ? "email" : "current-password"}
        required
        className="w-full bg-transparent font-mono text-[14px] tracking-tight text-zinc-100 outline-none placeholder:text-zinc-600"
      />
    </label>
  );
}

function PrimaryButton({
  loading,
  label,
  loadingLabel,
}: {
  loading: boolean;
  label: string;
  loadingLabel: string;
}) {
  return (
    <button
      type="submit"
      disabled={loading}
      className="group relative mt-3 inline-flex h-10 w-full items-center justify-center overflow-hidden border border-emerald-400/40 bg-emerald-400/5 px-4 text-[13px] font-medium tracking-wide text-emerald-200 transition-colors hover:bg-emerald-400/10 disabled:cursor-not-allowed disabled:opacity-60"
    >
      <span className="font-mono text-emerald-400/80">{loading ? "[…] " : "[→] "}</span>
      <span className="ml-1 font-sans">{loading ? loadingLabel : label}</span>
    </button>
  );
}

function SecondaryLink({
  onClick,
  label,
}: {
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="mt-2 self-start font-mono text-[11.5px] tracking-tight text-zinc-500 underline-offset-4 transition-colors hover:text-emerald-300 hover:underline"
    >
      $ {label}
    </button>
  );
}

function FormError({ message }: { message: string }) {
  return (
    <div className="flex items-baseline gap-3 border border-rose-500/30 bg-rose-500/5 px-3 py-2 font-mono text-[12px] text-rose-300">
      <span className="text-rose-400">[err]</span>
      <span>{message}</span>
    </div>
  );
}

function MagicLinkSent({ email, onReset }: { email: string; onReset: () => void }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="border border-emerald-400/30 bg-emerald-400/5 p-4">
        <div className="flex items-baseline gap-2 font-mono text-[12px] text-emerald-300">
          <span className="text-emerald-400">[ok]</span>
          <span>magic link sent</span>
        </div>
        <div className="mt-2 font-mono text-[12px] leading-relaxed text-zinc-400">
          to <span className="text-zinc-100">{email}</span>
          <br />
          expires in 10 minutes.
        </div>
      </div>
      <SecondaryLink onClick={onReset} label="use a different email" />
    </div>
  );
}
