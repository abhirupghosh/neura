"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  GITHUB_USER_MESSAGE_SOURCE,
  completeGitHubUserConnect,
  disconnectGitHubUser,
  isGitHubUserConnectedMessage,
  openGitHubConnectPopup,
  useGitHubUserConnection,
} from "@/lib/api/github-user";

/** Fixed landing codes from `/api/github-user/connect/callback`. */
const CALLBACK_ERRORS: Record<string, string> = {
  denied: "GitHub authorization was cancelled.",
  expired: "The GitHub connection request expired. Try again.",
  browser_mismatch: "Finish connecting in the same browser window that started it.",
  exchange_failed: "GitHub did not complete the connection. Try again.",
  not_configured: "Acting on GitHub as yourself is not set up yet. Ask an admin.",
};

function readHash(): URLSearchParams {
  const raw = window.location.hash.startsWith("#")
    ? window.location.hash.slice(1)
    : window.location.hash;
  return new URLSearchParams(raw);
}

function clearHash() {
  const url = new URL(window.location.href);
  url.hash = "";
  window.history.replaceState({}, "", `${url.pathname}${url.search}`);
}

/**
 * Settings section: the GitHub account Neura acts as on PR screens, with
 * connect / reconnect / disconnect. Also the landing page of the connect
 * popup: it finishes `#github_user_pending=...` in the signed-in session and
 * tells the opener.
 */
export function GitHubUserConnectionPanel() {
  const { data, isLoading, mutate } = useGitHubUserConnection();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const completingRef = useRef(false);

  useEffect(() => {
    const params = readHash();
    const failure = params.get("github_user_error");
    if (failure) {
      setMessage(CALLBACK_ERRORS[failure] ?? CALLBACK_ERRORS.exchange_failed);
      clearHash();
      return;
    }
    const token = params.get("github_user_pending");
    if (!token || completingRef.current) return;
    completingRef.current = true;
    setBusy(true);
    void (async () => {
      try {
        const connection = await completeGitHubUserConnect(token);
        const text = `Connected GitHub as ${connection.github_login ?? "your account"}`;
        setMessage(text);
        clearHash();
        await mutate(connection, { revalidate: false });
        if (window.opener) {
          window.opener.postMessage(
            { source: GITHUB_USER_MESSAGE_SOURCE, ok: true, message: text },
            window.location.origin,
          );
          window.close();
        }
      } catch (err) {
        setMessage(err instanceof Error ? err.message : "Could not finish connecting GitHub");
        clearHash();
      } finally {
        setBusy(false);
      }
    })();
  }, [mutate]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (!isGitHubUserConnectedMessage(event)) return;
      void mutate();
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [mutate]);

  const connect = async () => {
    setMessage("");
    setBusy(true);
    try {
      await openGitHubConnectPopup();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not start GitHub authorization");
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    setMessage("");
    setBusy(true);
    try {
      const result = await disconnectGitHubUser();
      setMessage(
        result.revoked_on_github
          ? "Disconnected. Neura's access was revoked on GitHub."
          : "Disconnected. Neura deleted its copy; you can also revoke the app in your GitHub settings.",
      );
      await mutate();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Disconnect failed");
    } finally {
      setBusy(false);
    }
  };

  const state = data?.state ?? "not_connected";
  const login = data?.github_login;

  return (
    <section className="space-y-4" data-testid="github-user-connection">
      <h2 className="text-lg font-semibold">Act on GitHub as yourself</h2>
      <div className="rounded-lg border p-6 space-y-4">
        <p className="text-sm text-muted-foreground">
          Lets PR screens comment, reply, resolve threads, approve, request changes and merge
          as you, so approvals count as your own reviews. Neura uses the Neura GitHub App on
          your behalf: it can only do what your GitHub account can do, on repositories where
          the App is installed. The token stays on the server.
        </p>
        {isLoading ? (
          <p className="text-sm text-muted-foreground">Checking connection</p>
        ) : (
          <div className="flex items-center justify-between gap-4">
            <div>
              <div className="text-sm font-medium">GitHub</div>
              <div className="text-sm text-muted-foreground">
                {state === "active" && login && (
                  <>
                    Connected as{" "}
                    <a
                      href={`https://github.com/${encodeURIComponent(login)}`}
                      target="_blank"
                      rel="noreferrer"
                      className="underline underline-offset-2"
                    >
                      {login}
                    </a>
                  </>
                )}
                {state === "reconnect_required" &&
                  `Connection for ${login ?? "your account"} expired or was revoked`}
                {state === "not_connected" && "Not connected"}
              </div>
            </div>
            <div className="flex gap-2">
              {state !== "active" && (
                <Button size="sm" disabled={busy} onClick={connect}>
                  {state === "reconnect_required" ? "Reconnect GitHub" : "Connect GitHub"}
                </Button>
              )}
              {state !== "not_connected" && (
                <Button variant="outline" size="sm" disabled={busy} onClick={disconnect}>
                  Disconnect
                </Button>
              )}
            </div>
          </div>
        )}
        {message && (
          <p className="text-sm text-muted-foreground" role="status">
            {message}
          </p>
        )}
      </div>
    </section>
  );
}
