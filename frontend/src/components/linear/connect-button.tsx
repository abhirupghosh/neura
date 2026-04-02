"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  getLinearOAuthStatus,
  getLinearOAuthUrl,
  disconnectLinear,
} from "@/lib/api";

export function ConnectButton() {
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    getLinearOAuthStatus()
      .then((status) => {
        setConnected(status.connected);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleConnect = async () => {
    setError("");
    try {
      const { authorize_url } = await getLinearOAuthUrl(window.location.origin);
      window.location.href = authorize_url;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start OAuth flow");
    }
  };

  const handleDisconnect = async () => {
    setError("");
    try {
      await disconnectLinear();
      setConnected(false);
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
          <span className="text-sm">Connected to Linear</span>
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
        Connect Linear
      </Button>
      {error && <p className="text-sm text-red-600">{error}</p>}
    </div>
  );
}
