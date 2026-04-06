"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  getGitHubOAuthStatus,
  getGitHubOAuthUrl,
  disconnectGitHub,
} from "@/lib/api";

export function GitHubConnectButton() {
  const [connected, setConnected] = useState(false);
  const [githubLogin, setGitHubLogin] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    getGitHubOAuthStatus()
      .then((status) => {
        setConnected(status.connected);
        setGitHubLogin(status.github_login || "");
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleConnect = async () => {
    setError("");
    try {
      const { authorize_url } = await getGitHubOAuthUrl(window.location.origin);
      window.location.href = authorize_url;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start OAuth flow");
    }
  };

  const handleDisconnect = async () => {
    setError("");
    try {
      await disconnectGitHub();
      setConnected(false);
      setGitHubLogin("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to disconnect");
    }
  };

  if (loading) {
    return <div className="text-sm text-muted-foreground">Checking connection...</div>;
  }

  if (connected) {
    return (
      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2">
          <div className="h-2 w-2 rounded-full bg-green-500" />
          <span className="text-sm">
            Connected to GitHub{githubLogin ? ` as ${githubLogin}` : ""}
          </span>
        </div>
        <Button variant="outline" size="sm" onClick={handleDisconnect}>
          Disconnect
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <Button onClick={handleConnect} size="sm">
        Connect GitHub
      </Button>
      {error && <p className="text-sm text-red-600">{error}</p>}
    </div>
  );
}
