"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  GITHUB_USER_MESSAGE_SOURCE,
  GitHubUserActionError,
  completeGitHubUserConnect,
  getGitHubUserConnection,
  type GitHubUserConnection,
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

/**
 * Failures that leave the pending connection on the server, so the handle in the
 * URL can still finish it: a network error, a 5xx (storage hiccup), 429 (rate
 * limit, rejected before the handle is read) and 401 (the session lapsed; sign in
 * again and retry). Any other 4xx (expired, wrong user, account in use) is final.
 */
function isRetryable(err: unknown): boolean {
  if (!(err instanceof GitHubUserActionError)) return true;
  return err.status === 401 || err.status === 429 || err.status >= 500;
}

/** A 5xx or a dropped connection: the server may have saved before answering. */
function isAmbiguous(err: unknown): boolean {
  return !(err instanceof GitHubUserActionError) || err.status >= 500;
}

/**
 * Whether `after` is a connection made since `before` was read. Every connect
 * restarts `connected_at`, so an unchanged active connection (say, one another
 * window made) proves nothing about this handle. `before` is `null` when it could
 * not be read: then nothing proves the attempt landed.
 */
function isNewConnection(
  before: GitHubUserConnection | null,
  after: GitHubUserConnection | undefined,
): boolean {
  if (before === null || after?.state !== "active" || !after.connected_at) return false;
  if (before.state !== "active" || !before.connected_at) return true;
  const was = Date.parse(before.connected_at);
  const now = Date.parse(after.connected_at);
  return Number.isFinite(was) && Number.isFinite(now) && now > was;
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
  const [retryToken, setRetryToken] = useState<string | null>(null);

  const finish = useCallback(
    async (token: string) => {
      completingRef.current = true;
      setRetryToken(null);
      setBusy(true);
      const before = await getGitHubUserConnection().catch(() => null);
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
        // The server may have committed before the response was lost (a 504 or a
        // dropped connection). Only a connection newer than the one read before this
        // attempt proves that; a definite 4xx answer is never second-guessed.
        const fresh = await mutate().catch(() => undefined);
        if (isAmbiguous(err) && isNewConnection(before, fresh)) {
          setMessage(`Connected GitHub as ${fresh?.github_login ?? "your account"}`);
          clearHash();
          return;
        }
        setMessage(err instanceof Error ? err.message : "Could not finish connecting GitHub");
        if (isRetryable(err)) {
          // Keep the handle (in the URL too, so a reload can still finish it).
          setRetryToken(token);
        } else {
          clearHash();
        }
      } finally {
        completingRef.current = false;
        setBusy(false);
      }
    },
    [mutate],
  );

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
    void finish(token);
  }, [finish]);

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
      // A parked connection from an earlier failed attempt must not finish after this
      // (the server refuses it too): drop the retry handle and the URL fragment.
      setRetryToken(null);
      clearHash();
      setMessage(
        result.revoked_on_github
          ? "Disconnected. Neura deleted its copy and GitHub accepted the revoke request."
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
    <section className="space-y-3" data-testid="github-user-connection">
      <h2 className="font-heading text-h5 text-foreground">Act on GitHub as yourself</h2>
      <div className="space-y-4 rounded-lg border border-border bg-bg-surface p-5">
        <p className="text-body-sm text-muted-foreground">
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
              {retryToken && (
                <Button size="sm" disabled={busy} onClick={() => void finish(retryToken)}>
                  Finish connecting
                </Button>
              )}
              {state !== "active" && !retryToken && (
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
