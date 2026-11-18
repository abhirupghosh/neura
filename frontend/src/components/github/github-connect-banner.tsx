"use client";

import { useCallback, useEffect, useState } from "react";
import { TriangleAlert } from "lucide-react";
import { Alert, AlertAction, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  isGitHubUserConnectedMessage,
  openGitHubConnectPopup,
  useGitHubUserConnection,
  type GitHubUserConnection,
} from "@/lib/api/github-user";

/**
 * Warning banner for PR screens when the user's GitHub account is not
 * connected (or the connection expired). Renders nothing once connected.
 *
 * Drop it above any control that calls `@/lib/api/github-user`. The banner
 * owns its own status fetch (shared SWR key, so every banner and the Settings
 * panel stay in sync) and refreshes when the connect popup reports success.
 */
export function GitHubConnectBanner({
  className,
  onConnected,
}: {
  className?: string;
  /** Called after the connect popup reports success. */
  onConnected?: (connection: GitHubUserConnection | undefined) => void;
}) {
  const { data, isLoading, mutate } = useGitHubUserConnection();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const onMessage = useCallback(
    (event: MessageEvent) => {
      if (!isGitHubUserConnectedMessage(event)) return;
      setBusy(false);
      void mutate().then((next) => onConnected?.(next));
    },
    [mutate, onConnected],
  );

  useEffect(() => {
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onMessage]);

  if (isLoading || !data || data.state === "active") return null;

  const reconnect = data.state === "reconnect_required";

  const connect = async () => {
    setError("");
    setBusy(true);
    try {
      await openGitHubConnectPopup();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start GitHub authorization");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Alert variant="warning" className={className} data-testid="github-connect-banner">
      <TriangleAlert aria-hidden="true" />
      <AlertTitle>
        {reconnect
          ? "Your GitHub connection needs to be renewed."
          : "Your GitHub account isn't connected."}
      </AlertTitle>
      <AlertDescription>
        <p>
          {reconnect ? "Reconnect it" : "Connect it"} to comment, reply, resolve and approve
          as yourself. Neura acts with your own GitHub permissions, and only on repositories
          where the Neura GitHub App is installed.
        </p>
        {error && <p role="status">{error}</p>}
      </AlertDescription>
      <AlertAction>
        <Button size="xs" disabled={busy} onClick={connect}>
          {reconnect ? "Reconnect GitHub" : "Connect GitHub"}
        </Button>
      </AlertAction>
    </Alert>
  );
}
