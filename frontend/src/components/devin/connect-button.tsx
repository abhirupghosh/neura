"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getDevinStatus, connectDevin, disconnectDevin } from "@/lib/api";

export function DevinConnectButton() {
  const [connected, setConnected] = useState(false);
  const [principalName, setPrincipalName] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    getDevinStatus()
      .then((status) => {
        setConnected(status.connected);
        setPrincipalName(status.devin_principal_name || "");
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleConnect = async () => {
    if (!apiKey.trim()) {
      setError("Please enter your Devin API key.");
      return;
    }
    setError("");
    setSubmitting(true);
    try {
      const result = await connectDevin(apiKey.trim());
      setConnected(true);
      setPrincipalName(result.devin_principal_name || "");
      setApiKey("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to connect Devin");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDisconnect = async () => {
    setError("");
    try {
      await disconnectDevin();
      setConnected(false);
      setPrincipalName("");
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
            Connected to Devin{principalName ? ` as ${principalName}` : ""}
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
      <div className="flex items-center gap-2">
        <Input
          type="password"
          placeholder="Devin API key"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && !submitting && handleConnect()}
          className="max-w-xs"
        />
        <Button size="sm" onClick={handleConnect} disabled={submitting}>
          {submitting ? "Connecting..." : "Connect"}
        </Button>
      </div>
      {error && <p className="text-sm text-red-600">{error}</p>}
    </div>
  );
}
