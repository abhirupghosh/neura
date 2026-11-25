"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import useSWR from "swr";
import { Button } from "@/components/ui/button";
import {
  completeIdentityLink,
  listIdentityLinks,
  unlinkIdentity,
  type IdentityLink,
} from "@/lib/api";

const SWR_KEY = "identity-links";

function isIdentityMessageOrigin(origin: string): boolean {
  if (origin === window.location.origin) return true;
  try {
    const host = new URL(origin).hostname;
    return host === "api.neura.abhirupghosh.com";
  } catch {
    return false;
  }
}

function openIdentityPopup(provider: "github" | "slack") {
  const width = 600;
  const height = 720;
  const left = Math.max(0, window.screenX + (window.outerWidth - width) / 2);
  const top = Math.max(0, window.screenY + (window.outerHeight - height) / 2);
  window.open(
    `/api/proxy/identities/${provider}/begin`,
    `neura-${provider}`,
    `popup=yes,width=${width},height=${height},left=${left},top=${top}`
  );
}

export function IdentityConnectPanel() {
  const { data, mutate, isLoading } = useSWR<IdentityLink[]>(SWR_KEY, listIdentityLinks);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const completingRef = useRef(false);

  useEffect(() => {
    const raw = window.location.hash.startsWith("#")
      ? window.location.hash.slice(1)
      : window.location.hash;
    const token = new URLSearchParams(raw).get("identity_pending");
    if (!token || completingRef.current) return;
    completingRef.current = true;
    setBusy("confirm");
    void (async () => {
      try {
        const link = await completeIdentityLink(token);
        const text = `Connected ${link.provider} (${link.external_id})`;
        setMessage(text);
        await mutate();
        const url = new URL(window.location.href);
        url.hash = "";
        window.history.replaceState({}, "", `${url.pathname}${url.search}`);
        if (window.opener) {
          window.opener.postMessage(
            {
              source: "neura-identity",
              provider: link.provider,
              ok: true,
              message: text,
            },
            window.location.origin,
          );
          window.close();
        }
      } catch (err) {
        setMessage(err instanceof Error ? err.message : "Could not finish connecting");
      } finally {
        setBusy(null);
      }
    })();
  }, [mutate]);

  const onMessage = useCallback(
    (event: MessageEvent) => {
      if (!isIdentityMessageOrigin(event.origin)) return;
      const data = event.data;
      if (!data || data.source !== "neura-identity") return;
      setMessage(data.ok ? data.message : data.message || "Could not connect");
      void mutate();
    },
    [mutate]
  );

  useEffect(() => {
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onMessage]);

  const links = data ?? [];
  const github = links.find((row) => row.provider === "github");
  const slack = links.find((row) => row.provider === "slack");

  const disconnect = async (provider: "github" | "slack") => {
    setBusy(provider);
    setMessage("");
    try {
      await unlinkIdentity(provider);
      await mutate();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Unlink failed");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="space-y-3">
      <h2 className="font-heading text-h5 text-foreground">Your accounts</h2>
      <div className="space-y-5 rounded-lg border border-border bg-bg-surface p-5">
        <p className="text-body-sm text-muted-foreground">
          Connect the Slack and GitHub accounts that belong to your
          @abhirupghosh.com email. One click opens the provider&apos;s own window.
          Neura stores the login, not the token.
        </p>
        {isLoading ? (
          <p className="text-sm text-muted-foreground">Checking links</p>
        ) : (
          <div className="space-y-4">
            <IdentityRow
              label="GitHub"
              connected={github?.external_id}
              busy={busy === "github" || busy === "confirm"}
              onConnect={() => openIdentityPopup("github")}
              onDisconnect={() => disconnect("github")}
            />
            <IdentityRow
              label="Slack"
              emphasis="quiet"
              connected={slack?.external_id}
              busy={busy === "slack" || busy === "confirm"}
              onConnect={() => openIdentityPopup("slack")}
              onDisconnect={() => disconnect("slack")}
            />
          </div>
        )}
        {message && <p className="text-sm text-muted-foreground">{message}</p>}
      </div>
    </section>
  );
}

function IdentityRow({
  label,
  emphasis = "primary",
  connected,
  busy,
  onConnect,
  onDisconnect,
}: {
  label: string;
  emphasis?: "primary" | "quiet";
  connected?: string;
  busy: boolean;
  onConnect: () => void;
  onDisconnect: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <div className="text-sm font-medium">{label}</div>
        <div className="text-sm text-muted-foreground">
          {connected ? `Connected as ${connected}` : "Not connected"}
        </div>
      </div>
      {connected ? (
        <Button variant="outline" size="sm" disabled={busy} onClick={onDisconnect}>
          Disconnect
        </Button>
      ) : (
        <Button
          size="sm"
          variant={emphasis === "quiet" ? "outline" : "default"}
          disabled={busy}
          onClick={onConnect}
        >
          Connect {label}
        </Button>
      )}
    </div>
  );
}
