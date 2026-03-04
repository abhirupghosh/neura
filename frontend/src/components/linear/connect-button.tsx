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
  const [linearUserId, setLinearUserId] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getLinearOAuthStatus()
      .then((status) => {
        setConnected(status.connected);
        setLinearUserId(status.linear_user_id || "");
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleConnect = async () => {
    try {
      const { authorize_url } = await getLinearOAuthUrl();
      window.location.href = authorize_url;
    } catch {
      // handle error
    }
  };

  const handleDisconnect = async () => {
    try {
      await disconnectLinear();
      setConnected(false);
      setLinearUserId("");
    } catch {
      // handle error
    }
  };

  if (loading) {
    return <div className="text-sm text-muted-foreground">Checking...</div>;
  }

  if (connected) {
    return (
      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2">
          <div className="h-2 w-2 rounded-full bg-green-500" />
          <span className="text-sm">
            Connected{linearUserId ? ` (${linearUserId})` : ""}
          </span>
        </div>
        <Button variant="outline" size="sm" onClick={handleDisconnect}>
          Disconnect
        </Button>
      </div>
    );
  }

  return (
    <Button onClick={handleConnect} size="sm">
      Connect Linear
    </Button>
  );
}
