"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { getLinearAdminConfig, saveLinearAdminConfig } from "@/lib/api";

function maskValue(value: string): string {
  if (!value || value.length <= 6) return value ? "••••••" : "";
  return "••••••" + value.slice(-6);
}

export function OAuthSetupWizard() {
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [redirectUri, setRedirectUri] = useState("");
  const [webhookSecret, setWebhookSecret] = useState("");
  const [configured, setConfigured] = useState(false);
  const [webhookConfigured, setWebhookConfigured] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    getLinearAdminConfig()
      .then((config) => {
        setClientId(config.client_id || "");
        setRedirectUri(config.redirect_uri || "");
        setConfigured(config.configured);
        setWebhookConfigured(config.webhook_secret_configured);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleSave = async () => {
    setSaving(true);
    setError("");
    try {
      const result = await saveLinearAdminConfig({
        client_id: clientId,
        client_secret: clientSecret,
        redirect_uri: redirectUri,
        webhook_secret: webhookSecret,
      });
      setConfigured(result.configured);
      setWebhookConfigured(result.webhook_secret_configured);
      setClientSecret("");
      setWebhookSecret("");
      setExpanded(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save configuration");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return <div className="text-sm text-muted-foreground">Loading...</div>;
  }

  if (configured && !expanded) {
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <div className="h-2 w-2 rounded-full bg-green-500" />
          <span className="text-sm">OAuth app configured</span>
          <span className="text-xs text-muted-foreground">
            (Client ID: {maskValue(clientId)})
          </span>
        </div>
        <Button variant="outline" size="sm" onClick={() => setExpanded(true)}>
          Edit Configuration
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {configured && (
        <div className="flex items-center justify-between">
          <div className="rounded-md bg-green-50 p-3 text-sm text-green-800 dark:bg-green-900/20 dark:text-green-300 flex-1">
            Linear OAuth is configured.
          </div>
          <button
            className="ml-3 text-xs text-muted-foreground underline"
            onClick={() => setExpanded(false)}
          >
            collapse
          </button>
        </div>
      )}
      <div className="space-y-3">
        <div>
          <label className="block text-sm font-medium mb-1">Client ID</label>
          <input
            type="text"
            value={clientId}
            onChange={(e) => setClientId(e.target.value)}
            className="w-full rounded-md border px-3 py-2 text-sm"
            placeholder="Your Linear OAuth App Client ID"
          />
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">
            Client Secret
          </label>
          <input
            type="password"
            value={clientSecret}
            onChange={(e) => setClientSecret(e.target.value)}
            className="w-full rounded-md border px-3 py-2 text-sm"
            placeholder={configured ? "Leave blank to keep existing" : "Your Client Secret"}
          />
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">
            Redirect URI
          </label>
          <input
            type="text"
            value={redirectUri}
            onChange={(e) => setRedirectUri(e.target.value)}
            className="w-full rounded-md border px-3 py-2 text-sm"
            placeholder="https://your-app.com/settings/linear/callback"
          />
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">
            Webhook Secret
          </label>
          <input
            type="password"
            value={webhookSecret}
            onChange={(e) => setWebhookSecret(e.target.value)}
            className="w-full rounded-md border px-3 py-2 text-sm"
            placeholder={
              webhookConfigured
                ? "Leave blank to keep existing webhook secret"
                : "Linear webhook signing secret"
            }
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Optional but recommended for near-real-time sync from Linear webhooks.
          </p>
        </div>
        <Button onClick={handleSave} disabled={saving || !clientId} size="sm">
          {saving ? "Saving..." : configured ? "Update Configuration" : "Save Configuration"}
        </Button>
        {error && <p className="text-sm text-red-600">{error}</p>}
      </div>
    </div>
  );
}
