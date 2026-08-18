"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  Copy,
  ExternalLink,
  KeyRound,
  Loader2,
  Monitor,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/tabs";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  type ApiTokenItem,
  type MintedApiToken,
  useApiTokens,
} from "@/lib/account/use-api-token";

// Production MCP endpoints. Kept as module-level constants so the snippet
// strings stay diff-friendly and the public guide URL is a single source of
// truth that we can swap if Railway aliases change.
const MCP_SERVER_URL = "https://api.neura.abhirupghosh.com/mcp/agent-workbench/";
const MCP_SETUP_GUIDE_URL =
  "https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup";

const CLAUDE_CODE_SNIPPET = `{
  "mcpServers": {
    "neura-agent-workbench": {
      "type": "http",
      "url": "${MCP_SERVER_URL}",
      "headers": {
        "Authorization": "Bearer \${NEURA_API_TOKEN}"
      }
    }
  }
}`;

const CODEX_SNIPPET = `[mcp_servers.neura-agent-workbench]
type = "http"
url = "${MCP_SERVER_URL}"
headers = { Authorization = "Bearer \${NEURA_API_TOKEN}" }`;

// Cursor uses the same shape as Claude Code (.cursor/mcp.json).
const CURSOR_SNIPPET = CLAUDE_CODE_SNIPPET;

const SHELL_EXPORT_SNIPPET =
  'export NEURA_API_TOKEN="$(tr -d \'\\n\' < ~/.config/neura/api-token)"';

const TOKEN_FILE_SNIPPET = `umask 077
mkdir -p ~/.config/neura
printf '%s\\n' "<paste-token>" > ~/.config/neura/api-token
export NEURA_API_TOKEN="$(tr -d '\\n' < ~/.config/neura/api-token)"`;

function tokenSaveSnippet(rawToken: string): string {
  return `umask 077
mkdir -p ~/.config/neura
printf '%s\\n' '${rawToken}' > ~/.config/neura/api-token
export NEURA_API_TOKEN="$(tr -d '\\n' < ~/.config/neura/api-token)"`;
}

type Toast = { type: "success" | "error"; message: string };

function formatIssuedAt(iso: string | null): string {
  if (!iso) return "Not set";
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
    <output
      aria-live="polite"
      className={`rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "bg-surface-success text-surface-success-foreground border border-surface-success-border"
          : "bg-surface-error text-surface-error-foreground border border-surface-error-border"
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
    </output>
  );
}

function RevealedTokenDialog({
  minted,
  onDismiss,
}: {
  minted: MintedApiToken | null;
  onDismiss: () => void;
}) {
  if (!minted) return null;
  return (
    <RevealedTokenDialogContent
      key={minted.token}
      minted={minted}
      onDismiss={onDismiss}
    />
  );
}

function RevealedTokenDialogContent({
  minted,
  onDismiss,
}: {
  minted: MintedApiToken;
  onDismiss: () => void;
}) {
  const [copied, setCopied] = useState(false);

  // Blur the dialog content (visibility-change) so the raw value isn't left
  // sitting on screen if the user tabs away mid-flow.
  useEffect(() => {
    const handleVisibility = () => {
      if (document.visibilityState === "hidden") {
        setCopied(false);
      }
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () =>
      document.removeEventListener("visibilitychange", handleVisibility);
  }, []);

  const handleCopy = useCallback(async () => {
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
      open={true}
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
            Save it to{" "}
            <code className="font-mono text-xs">~/.config/neura/api-token</code>{" "}
            (mode 0600) or export{" "}
            <code className="font-mono text-xs">NEURA_API_TOKEN</code>. We
            won&apos;t show it again; only the short fingerprint remains
            visible after you close this dialog.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div
            data-testid="revealed-token"
            className="rounded-md border bg-muted/40 p-3 font-mono text-xs break-all"
          >
            {minted.token}
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label="Copy token"
            onClick={handleCopy}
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
          <CopyableCodeBlock
            value={tokenSaveSnippet(minted.token)}
            label="save to ~/.config/neura/api-token"
            testId="revealed-token-save"
            language="bash"
          />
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
  token,
  open,
  busy,
  onCancel,
  onConfirm,
}: {
  token: ApiTokenItem | null;
  open: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const copy = useMemo(() => {
    const label = token?.name ? `“${token.name}”` : "this token";
    return {
      title: "Revoke API token?",
      description: `Revoking ${label} invalidates it immediately. Other tokens keep working. Anything still using this value will get 401.`,
      action: "Revoke token",
    };
  }, [token]);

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
            variant="destructive"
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

function GenerateTokenDialog({
  open,
  busy,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (name: string) => void;
}) {
  const [name, setName] = useState("");

  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!value && !busy) {
          setName("");
          onCancel();
        }
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Generate API token</DialogTitle>
          <DialogDescription>
            Give this token a name so you can tell it apart later (laptop,
            Claude Code, CI). The raw value is shown once.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor="token-name">Name</Label>
          <Input
            id="token-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Untitled token"
            maxLength={64}
            autoComplete="off"
            disabled={busy}
          />
        </div>
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              setName("");
              onCancel();
            }}
            disabled={busy}
          >
            Cancel
          </Button>
          <Button
            type="button"
            onClick={() => onConfirm(name.trim())}
            disabled={busy}
          >
            {busy ? (
              <>
                <Loader2 className="size-4 animate-spin" /> Generating…
              </>
            ) : (
              "Create token"
            )}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * A tiny code-block + copy-button pair. Matches the look of the token reveal
 * dialog (`size="sm"`, `variant="outline"`, transient "Copied" affordance via
 * a 2s window timeout) so users see one consistent copy interaction on the
 * page.
 */
function CopyableCodeBlock({
  value,
  label,
  testId,
  language,
}: {
  value: string;
  label: string;
  testId?: string;
  language?: string;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2_000);
    } catch {
      setCopied(false);
    }
  }, [value]);

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium text-muted-foreground">
          {label}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={handleCopy}
          aria-label={`Copy ${label}`}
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
      <pre
        data-testid={testId}
        data-language={language}
        className="rounded-md border bg-muted/40 p-3 font-mono text-xs overflow-x-auto whitespace-pre"
      >
        {value}
      </pre>
    </div>
  );
}

function McpSetupCard({ tokenExists }: { tokenExists: boolean }) {
  const [urlCopied, setUrlCopied] = useState(false);

  const handleCopyUrl = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(MCP_SETUP_GUIDE_URL);
      setUrlCopied(true);
      window.setTimeout(() => setUrlCopied(false), 2_000);
    } catch {
      setUrlCopied(false);
    }
  }, []);

  return (
    <section
      data-testid="mcp-setup-card"
      className="rounded-lg border p-6 space-y-5"
    >
      <div className="space-y-1">
        <h2 className="text-sm font-semibold">Use your token with an MCP client</h2>
        <p className="text-xs text-muted-foreground">
          Paste this into your agent&apos;s MCP config, then export the token in
          your shell. The snippet uses{" "}
          <code className="font-mono bg-muted px-1 py-0.5 rounded">
            ${"{NEURA_API_TOKEN}"}
          </code>{" "}
          so it&apos;s safe to share.
        </p>
        {!tokenExists ? (
          <p
            data-testid="mcp-setup-hint"
            className="text-xs text-muted-foreground italic pt-1"
          >
            Generate a token above first; the snippets below show what
            you&apos;ll configure once you have one.
          </p>
        ) : null}
      </div>

      <Tabs defaultValue="claude-code" className="gap-3">
        <TabsList>
          <TabsTrigger value="claude-code">Claude Code</TabsTrigger>
          <TabsTrigger value="codex">Codex CLI</TabsTrigger>
          <TabsTrigger value="cursor">Cursor</TabsTrigger>
        </TabsList>

        <TabsContent value="claude-code" className="space-y-3">
          <CopyableCodeBlock
            value={CLAUDE_CODE_SNIPPET}
            label=".mcp.json"
            testId="mcp-snippet-claude-code"
            language="json"
          />
        </TabsContent>

        <TabsContent value="codex" className="space-y-3">
          <CopyableCodeBlock
            value={CODEX_SNIPPET}
            label="~/.codex/config.toml"
            testId="mcp-snippet-codex"
            language="toml"
          />
        </TabsContent>

        <TabsContent value="cursor" className="space-y-3">
          <CopyableCodeBlock
            value={CURSOR_SNIPPET}
            label=".cursor/mcp.json"
            testId="mcp-snippet-cursor"
            language="json"
          />
        </TabsContent>
      </Tabs>

      <div className="space-y-2">
        <p className="text-xs font-medium text-muted-foreground">
          Persist the write token once (mode 0600), then export it:
        </p>
        <CopyableCodeBlock
          value={TOKEN_FILE_SNIPPET}
          label="~/.config/neura/api-token"
          testId="mcp-snippet-token-file"
          language="bash"
        />
        <CopyableCodeBlock
          value={SHELL_EXPORT_SNIPPET}
          label="shell"
          testId="mcp-snippet-shell"
          language="bash"
        />
      </div>

      <div className="border-t pt-4 space-y-3">
        <p className="text-sm font-medium">
          Or, point your agent at the public guide
        </p>
        <p className="text-xs text-muted-foreground">
          Agents can fetch this URL directly, no auth needed. The page returns
          markdown with full client-config snippets for Claude Code, Codex CLI,
          and Cursor.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <a
            data-testid="mcp-setup-guide-link"
            href={MCP_SETUP_GUIDE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 font-mono text-xs underline underline-offset-2 break-all"
          >
            {MCP_SETUP_GUIDE_URL}
            <ExternalLink aria-hidden className="size-3 shrink-0" />
          </a>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleCopyUrl}
            aria-label="Copy guide URL"
          >
            {urlCopied ? (
              <>
                <Check className="size-4" /> Copied
              </>
            ) : (
              <>
                <Copy className="size-4" /> Copy URL
              </>
            )}
          </Button>
        </div>
      </div>
    </section>
  );
}

function MobileTokenNotice({
  kind,
  testId,
}: {
  kind: "active" | "empty";
  testId: string;
}) {
  // Token mint / rotate / revoke all reveal a one-shot secret. On a phone the
  // copy-to-clipboard handoff is fragile (chip-narrow viewport, browser may
  // background the tab) and the password manager flow is nonexistent. We keep
  // status visible (read-only badge above this notice) but lock the mutation
  // surface to desktop. Phase 7 mobile audit (NEURA-509).
  return (
    <div
      data-testid={testId}
      className="flex items-start gap-3 rounded-md border border-border bg-muted/40 p-3 text-xs text-muted-foreground"
    >
      <Monitor className="mt-0.5 size-4 shrink-0 text-foreground" aria-hidden />
      <div className="space-y-1">
        <p className="font-medium text-foreground">Open on desktop</p>
        <p>
          {kind === "active"
            ? "Generating or revoking an API token reveals or destroys a secret. To avoid losing it on a phone, manage tokens from a screen at least 768px wide."
            : "Generating an API token reveals a one-shot secret you must copy into a config file. Use a screen at least 768px wide so you can paste it into your editor."}
        </p>
      </div>
    </div>
  );
}

export default function ApiKeysSettingsPage() {
  const { data, isLoading, error, mint, revoke } = useApiTokens();
  const isMobile = useIsMobile();

  const [toast, setToast] = useState<Toast | null>(null);
  const [minted, setMinted] = useState<MintedApiToken | null>(null);
  const [busyAction, setBusyAction] = useState<"generate" | "revoke" | null>(
    null,
  );
  const [generateOpen, setGenerateOpen] = useState(false);
  const [pendingRevoke, setPendingRevoke] = useState<ApiTokenItem | null>(null);

  const tokens = data?.tokens ?? [];
  const maxTokens = data?.max_tokens ?? 10;
  const atCap = tokens.length >= maxTokens;
  const exists = tokens.length > 0;

  const handleGenerate = useCallback(
    async (name: string) => {
      setBusyAction("generate");
      try {
        const result = await mint(name);
        setMinted(result);
        setGenerateOpen(false);
        setToast({ type: "success", message: "API token generated." });
      } catch (err) {
        setToast({
          type: "error",
          message: err instanceof Error ? err.message : "Failed to mint token.",
        });
      } finally {
        setBusyAction(null);
      }
    },
    [mint],
  );

  const handleRevoke = useCallback(async () => {
    if (!pendingRevoke) return;
    setBusyAction("revoke");
    try {
      await revoke(pendingRevoke.id);
      setPendingRevoke(null);
      setToast({ type: "success", message: "API token revoked." });
    } catch (err) {
      setToast({
        type: "error",
        message: err instanceof Error ? err.message : "Failed to revoke token.",
      });
    } finally {
      setBusyAction(null);
    }
  }, [pendingRevoke, revoke]);

  const dismissReveal = useCallback(() => {
    // Drop the raw token from React state — this is the contract: never
    // surface it again after the user dismisses the one-shot dialog.
    setMinted(null);
  }, []);

  return (
    <div className="space-y-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-bold">API keys</h1>
        <p className="text-sm text-muted-foreground">
          Personal tokens for the Neura API and hosted MCP servers
          (agent-workbench, docs, todo). Treat each one like a password. You
          can keep up to {maxTokens} active tokens.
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
          <div className="text-sm text-surface-error-foreground">
            Failed to load token status:{" "}
            {error instanceof Error ? error.message : "Unknown error"}
          </div>
        ) : exists ? (
          <div className="space-y-4" data-testid="active-token-card">
            <div className="flex items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="text-sm font-medium">
                  {tokens.length} active token{tokens.length === 1 ? "" : "s"}
                </p>
                <p className="text-xs text-muted-foreground">
                  {atCap
                    ? `Limit reached (${maxTokens}). Revoke one to mint another.`
                    : `${maxTokens - tokens.length} remaining of ${maxTokens}.`}
                </p>
              </div>
              {isMobile ? null : (
                <Button
                  type="button"
                  size="sm"
                  onClick={() => setGenerateOpen(true)}
                  disabled={busyAction !== null || atCap}
                >
                  Generate token
                </Button>
              )}
            </div>

            <ul className="space-y-3" data-testid="token-list">
              {tokens.map((token) => (
                <li
                  key={token.id}
                  data-testid="token-row"
                  className="flex flex-wrap items-start justify-between gap-3 rounded-md border p-3"
                >
                  <div className="space-y-1">
                    <p className="text-sm font-medium">{token.name}</p>
                    <p className="text-xs text-muted-foreground">
                      Fingerprint:{" "}
                      <span
                        data-testid="token-fingerprint"
                        className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded"
                      >
                        {token.fingerprint}
                      </span>
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Issued: {formatIssuedAt(token.issued_at)}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Last used: {formatIssuedAt(token.last_used_at)}
                    </p>
                  </div>
                  {isMobile ? null : (
                    <Button
                      type="button"
                      variant="destructive"
                      size="sm"
                      onClick={() => setPendingRevoke(token)}
                      disabled={busyAction !== null}
                    >
                      Revoke
                    </Button>
                  )}
                </li>
              ))}
            </ul>

            {isMobile ? (
              <MobileTokenNotice
                kind="active"
                testId="api-keys-mobile-notice-active"
              />
            ) : null}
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
                  server. You can add more later without rotating.
                </p>
              </div>
            </div>
            {isMobile ? (
              <MobileTokenNotice
                kind="empty"
                testId="api-keys-mobile-notice-empty"
              />
            ) : (
              <Button
                type="button"
                onClick={() => setGenerateOpen(true)}
                disabled={busyAction !== null}
              >
                Generate token
              </Button>
            )}
          </div>
        )}
      </section>

      <section className="rounded-lg border p-6 space-y-3">
        <h2 className="text-sm font-semibold">Where to use it</h2>
        <ul className="space-y-2 text-sm text-muted-foreground">
          <li>
            <span className="font-medium text-foreground">MCP</span>: set{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              NEURA_API_TOKEN
            </code>{" "}
            in your MCP client config (Claude Code, Codex CLI). See the{" "}
            <a
              href={MCP_SETUP_GUIDE_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-2"
            >
              agent-workbench setup guide
            </a>{" "}
            for the full setup.
          </li>
          <li>
            <span className="font-medium text-foreground">REST API</span>: send
            it as{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              Authorization: Bearer &lt;token&gt;
            </code>{" "}
            on any{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              /api/*
            </code>{" "}
            call. Large evidence uploads:{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              POST /api/evidence
            </code>{" "}
            with the token read from{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              ~/.config/neura/api-token
            </code>
            , or use the MCP{" "}
            <code className="font-mono text-xs bg-muted px-1.5 py-0.5 rounded">
              create_evidence_upload
            </code>{" "}
            curl (that curl talks to storage and must not include the token).
          </li>
        </ul>
      </section>

      <McpSetupCard tokenExists={exists} />

      <RevealedTokenDialog minted={minted} onDismiss={dismissReveal} />

      <GenerateTokenDialog
        open={generateOpen}
        busy={busyAction === "generate"}
        onCancel={() => setGenerateOpen(false)}
        onConfirm={handleGenerate}
      />

      <ConfirmDialog
        token={pendingRevoke}
        open={pendingRevoke !== null}
        busy={busyAction === "revoke"}
        onCancel={() => setPendingRevoke(null)}
        onConfirm={handleRevoke}
      />
    </div>
  );
}
