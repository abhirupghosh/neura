"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, Copy, KeyRound, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  type MintedApiToken,
  useApiToken,
} from "@/lib/account/use-api-token";

type Toast = { type: "success" | "error"; message: string };

type ConfirmKind = "rotate" | "revoke";

function formatIssuedAt(iso: string | null): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;

  const now = Date.now();
  const diffMs = now - parsed.getTime();
  const diffMinutes = Math.round(diffMs / 60_000);

  if (diffMinutes < 1) return "Just now";
  if (diffMinutes < 60) {
    return `${diffMinutes} minute${diffMinutes === 1 ? "" : "s"} ago`;
  }
  const diffHours = Math.round(diffMinutes / 60);
  if (diffHours < 24) {
    return `${diffHours} hour${diffHours === 1 ? "" : "s"} ago`;
  }
  const diffDays = Math.round(diffHours / 24);
  if (diffDays < 30) {
    return `${diffDays} day${diffDays === 1 ? "" : "s"} ago`;
  }
  return parsed.toLocaleDateString();
}

function ToastBanner({
  toast,
  onDismiss,
}: {
  toast: Toast | null;
  onDismiss: () => void;
}) {
  if (!toast) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      className={`rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "bg-green-50 text-green-800 border border-green-200"
          : "bg-red-50 text-red-800 border border-red-200"
      }`}
    >
      {toast.message}
      <button
        type="button"
        className="ml-4 underline text-xs"
        onClick={onDismiss}
      >
        dismiss
      </button>
    </div>
  );
}

function RevealedTokenDialog({
  minted,
  onDismiss,
}: {
  minted: MintedApiToken | null;
  onDismiss: () => void;
}) {
  const [copied, setCopied] = useState(false);

  // Blur the dialog content (visibility-change) so the raw value isn't left
  // sitting on screen if the user tabs away mid-flow.
  useEffect(() => {
    if (!minted) return;
    const handleVisibility = () => {
      if (document.visibilityState === "hidden") {
        setCopied(false);
      }
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () =>
      document.removeEventListener("visibilitychange", handleVisibility);
  }, [minted]);

  const handleCopy = useCallback(async () => {
    if (!minted) return;
    try {
      await navigator.clipboard.writeText(minted.token);
      setCopied(true);
      // The "Copied" affordance is intentionally transient — the raw value
      // never leaves this dialog and is dropped from React state on dismiss.
      window.setTimeout(() => setCopied(false), 2_000);
    } catch {
      setCopied(false);
    }
  }, [minted]);

  return (
    <Dialog
      open={Boolean(minted)}
      onOpenChange={(open) => {
        if (!open) onDismiss();
      }}
    >
      <DialogContent
        className="max-w-lg"
        onInteractOutside={(event) => event.preventDefault()}
        onEscapeKeyDown={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>Your new API token (shown once)</DialogTitle>
          <DialogDescription>
            Store this somewhere safe. We won&apos;t show it again — only the
            short fingerprint remains visible after you close this dialog.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div
            data-testid="revealed-token"
            className="rounded-md border bg-muted/40 p-3 font-mono text-xs break-all"
          >
            {minted?.token ?? ""}
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleCopy}
            disabled={!minted}
          >
            {copied ? (
              <>
                <Check className="size-4" /> Copied
              </>
            ) : (
              <>
                <Copy className="size-4" /> Copy
              </>
            )}
          </Button>
        </div>

        <DialogFooter>
          <Button type="button" onClick={onDismiss}>
            I&apos;ve copied it
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ConfirmDialog({
  kind,
  open,
  busy,
  onCancel,
  onConfirm,
}: {
  kind: ConfirmKind;
  open: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const copy = useMemo(() => {
    if (kind === "rotate") {
      return {
        title: "Rotate API token?",
        description:
          "Rotating invalidates the current token immediately. Any MCP clients, scripts, or CI jobs using it will need the new value.",
        action: "Rotate token",
      };
    }
    return {
      title: "Revoke API token?",
      description:
        "Revoking invalidates the current token immediately. You can generate a new one later, but anything using the existing token will stop working.",
      action: "Revoke token",
    };
  }, [kind]);

  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!value && !busy) onCancel();
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{copy.title}</DialogTitle>
          <DialogDescription>{copy.description}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={onCancel}
            disabled={busy}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant={kind === "revoke" ? "destructive" : "default"}
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? (
              <>
                <Loader2 className="size-4 animate-spin" /> Working…
              </>
            ) : (
              copy.action
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function ApiKeysSettingsPage() {
  const { data, isLoading, error, mint, revoke } = useApiToken();

  const [toast, setToast] = useState<Toast | null>(null);
  const [minted, setMinted] = useState<MintedApiToken | null>(null);
  const [busyAction, setBusyAction] = useState<
    "generate" | "rotate" | "revoke" | null
  >(null);
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null);

  const handleGenerate = useCallback(async () => {
    setBusyAction("generate");
    try {
      const result = await mint();
      setMinted(result);
      setToast({ type: "success", message: "API token generated." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Failed to mint token.",
      });
    } finally {
      setBusyAction(null);
    }
  }, [mint]);

  const handleRotate = useCallback(async () => {
    setBusyAction("rotate");
    try {
      const result = await mint();
      setMinted(result);
      setConfirm(null);
      setToast({ type: "success", message: "API token rotated." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Failed to rotate token.",
      });
    } finally {
      setBusyAction(null);
    }
  }, [mint]);

  const handleRevoke = useCallback(async () => {
    setBusyAction("revoke");
    try {
      await revoke();
      setConfirm(null);
      setToast({ type: "success", message: "API token revoked." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Failed to revoke token.",
      });
    } finally {
      setBusyAction(null);
    }
  }, [revoke]);

  const dismissReveal = useCallback(() => {
    // Drop the raw token from React state — this is the contract: never
    // surface it again after the user dismisses the one-shot dialog.
    setMinted(null);
  }, []);

  const exists = data?.exists === true;

  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-bold">API keys</h1>
        <p className="text-sm text-muted-foreground">
          Personal token for the Neura API and the design-system MCP server.
          Treat it like a password.
        </p>
      </header>

      <ToastBanner toast={toast} onDismiss={() => setToast(null)} />

      <section className="rounded-lg border p-6 space-y-6">
        {isLoading ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
            Loading token status…
          </div>
        ) : error ? (
          <div className="text-sm text-red-700">
            Failed to load token status:{" "}
            {error instanceof Error ? error.message : "Unknown error"}
          </div>
        ) : exists ? (
          <div className="space-y-4" data-testid="active-token-card">
            <div className="flex items-start gap-3">
              <span
                aria-hidden
                className="mt-1.5 inline-block size-2 rounded-full bg-emerald-500"
              />
              <div className="space-y-1">
                <p className="text-sm font-medium">
                  You have an active token
                </p>
                <p className="text-xs text-muted-foreground">
                  Fingerprint:{" "}
                  <span
                    data-testid="token-fingerprint"
                    className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded"
                  >
                    {data?.fingerprint ?? "—"}
                  </span>
                </p>
                <p className="text-xs text-muted-foreground">
                  Issued: {formatIssuedAt(data?.issued_at ?? null)}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setConfirm("rotate")}
                disabled={busyAction !== null}
              >
                Rotate
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                onClick={() => setConfirm("revoke")}
                disabled={busyAction !== null}
              >
                Revoke
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-4" data-testid="empty-token-card">
            <div className="flex items-start gap-3">
              <KeyRound
                aria-hidden
                className="mt-0.5 size-4 text-muted-foreground"
              />
              <div className="space-y-1">
                <p className="text-sm font-medium">
                  You don&apos;t have a token yet.
                </p>
                <p className="text-xs text-muted-foreground">
                  Generate one to authenticate against the Neura API and MCP
                  server.
                </p>
              </div>
            </div>
            <Button
              type="button"
              onClick={handleGenerate}
              disabled={busyAction !== null}
            >
              {busyAction === "generate" ? (
                <>
                  <Loader2 className="size-4 animate-spin" /> Generating…
                </>
              ) : (
                "Generate token"
              )}
            </Button>
          </div>
        )}
      </section>

      <section className="rounded-lg border p-6 space-y-3">
        <h2 className="text-sm font-semibold">Where to use it</h2>
        <ul className="space-y-2 text-sm text-muted-foreground">
          <li>
            <span className="font-medium text-foreground">MCP</span> — set{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              NEURA_API_TOKEN
            </code>{" "}
            in your MCP client config (Claude Code, Codex CLI). See the{" "}
            <a
              href="/design-system/docs"
              className="underline underline-offset-2"
            >
              design-system docs
            </a>{" "}
            for the full setup.
          </li>
          <li>
            <span className="font-medium text-foreground">REST API</span> — send
            it as{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              Authorization: Bearer &lt;token&gt;
            </code>{" "}
            on any{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              /api/*
            </code>{" "}
            call.
          </li>
        </ul>
      </section>

      <RevealedTokenDialog minted={minted} onDismiss={dismissReveal} />

      <ConfirmDialog
        kind="rotate"
        open={confirm === "rotate"}
        busy={busyAction === "rotate"}
        onCancel={() => setConfirm(null)}
        onConfirm={handleRotate}
      />
      <ConfirmDialog
        kind="revoke"
        open={confirm === "revoke"}
        busy={busyAction === "revoke"}
        onCancel={() => setConfirm(null)}
        onConfirm={handleRevoke}
      />
    </div>
  );
}
