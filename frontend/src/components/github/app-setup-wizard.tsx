"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  createGitHubAppManifest,
  getGitHubAppAdminConfig,
} from "@/lib/api";
import type { GitHubAppAdminConfig } from "@/lib/types";

const GITHUB_APP_REGISTER_URL = "https://github.com/settings/apps/new";

function maskAppId(appId: string): string {
  if (!appId) return "";
  if (appId.length <= 4) return "****";
  return "****" + appId.slice(-4);
}

function getDefaultRedirectUrl(): string {
  if (typeof window === "undefined") return "";
  return `${getDefaultBackendOrigin()}/api/github-app/manifest/callback`;
}

function getDefaultWebhookUrl(): string {
  if (typeof window === "undefined") return "";
  return `${getDefaultBackendOrigin()}/webhook/github`;
}

function getDefaultBackendOrigin(): string {
  if (typeof window === "undefined") return "";
  const origin = window.location.origin;
  if (origin === "https://neura.abhirupghosh.com") {
    return "https://neura-api.up.railway.app";
  }
  if (origin === "http://localhost:7891") {
    return "http://localhost:7892";
  }
  return origin;
}

function postManifestForm(
  manifest: Record<string, unknown>,
  state: string
): void {
  // The only documented way to register a GitHub App via manifest is to POST
  // an HTML form to https://github.com/settings/apps/new?state=<state> with a
  // hidden `manifest` field containing the JSON-stringified manifest.
  const form = document.createElement("form");
  form.method = "POST";
  form.action = `${GITHUB_APP_REGISTER_URL}?state=${encodeURIComponent(state)}`;
  form.style.display = "none";

  const manifestInput = document.createElement("input");
  manifestInput.type = "hidden";
  manifestInput.name = "manifest";
  manifestInput.value = JSON.stringify(manifest);
  form.appendChild(manifestInput);

  // GitHub's manifest endpoint also accepts state in the query string, but we
  // include it in the form body too for safety / parity with GitHub's docs.
  const stateInput = document.createElement("input");
  stateInput.type = "hidden";
  stateInput.name = "state";
  stateInput.value = state;
  form.appendChild(stateInput);

  document.body.appendChild(form);
  form.submit();
}

export function GitHubAppSetupWizard() {
  const [config, setConfig] = useState<GitHubAppAdminConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [reRegistering, setReRegistering] = useState(false);

  // Form fields for State 1
  const [name, setName] = useState("");
  const [homepageUrl, setHomepageUrl] = useState("");
  const [redirectUrl, setRedirectUrl] = useState("");
  const [hookUrl, setHookUrl] = useState("");

  useEffect(() => {
    getGitHubAppAdminConfig()
      .then((c) => {
        setConfig(c);
        // Sensible defaults pre-populated from window if available
        if (typeof window !== "undefined") {
          setHomepageUrl((prev) => prev || window.location.origin);
          setRedirectUrl((prev) => prev || getDefaultRedirectUrl());
          setHookUrl((prev) => prev || getDefaultWebhookUrl());
        }
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleRegister = async () => {
    setError("");
    if (!name.trim()) {
      setError("App name is required");
      return;
    }
    if (!homepageUrl.trim() || !redirectUrl.trim()) {
      setError("Homepage URL and redirect URL are required");
      return;
    }
    if (!hookUrl.trim()) {
      setError("Webhook URL is required");
      return;
    }
    setSubmitting(true);
    try {
      const { manifest, state } = await createGitHubAppManifest({
        name: name.trim(),
        url: homepageUrl.trim(),
        redirect_url: redirectUrl.trim(),
        hook_url: hookUrl.trim(),
      });
      postManifestForm(manifest, state);
      // The browser is now navigating to GitHub; no further work here.
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to start manifest flow"
      );
      setSubmitting(false);
    }
  };

  if (loading) {
    return <div className="text-sm text-muted-foreground">Loading...</div>;
  }

  // State 2: configured (and not currently re-registering)
  if (config?.configured && !reRegistering) {
    const appUrl = config.app_slug
      ? `https://github.com/apps/${config.app_slug}`
      : null;
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <div className="h-2 w-2 rounded-full bg-green-500" />
          <span className="text-sm">GitHub App configured</span>
        </div>
        <div className="rounded-md border p-3 text-sm space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground">App:</span>
            {appUrl ? (
              <a
                href={appUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium underline-offset-4 hover:underline"
              >
                {config.app_name || config.app_slug}
              </a>
            ) : (
              <span className="font-medium">
                {config.app_name || "—"}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground">App ID:</span>
            <span className="font-mono text-xs">
              {maskAppId(config.app_id)}
            </span>
          </div>
        </div>
        <button
          className="text-xs text-muted-foreground underline"
          onClick={() => setReRegistering(true)}
        >
          Re-register App
        </button>
      </div>
    );
  }

  // State 1: not configured (or re-registering)
  return (
    <div className="space-y-4">
      {config?.configured && reRegistering && (
        <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
          Re-registering will overwrite the existing GitHub App credentials
          for this Neura instance once you approve the new App on GitHub.
        </div>
      )}
      <p className="text-sm text-muted-foreground">
        Register a GitHub App for this Neura instance using the manifest flow.
        After clicking the button below you will be redirected to GitHub to
        review and create the App. GitHub will redirect you back here once it
        is registered.
      </p>
      <div className="space-y-3">
        <div>
          <label className="block text-sm font-medium mb-1">App name</label>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            placeholder="Neura (your-org)"
            disabled={submitting}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Must be unique across GitHub.
          </p>
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">
            Homepage URL
          </label>
          <input
            type="url"
            value={homepageUrl}
            onChange={(e) => setHomepageUrl(e.target.value)}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            placeholder="https://your-app.com"
            disabled={submitting}
          />
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">
            Manifest callback URL
          </label>
          <input
            type="url"
            value={redirectUrl}
            onChange={(e) => setRedirectUrl(e.target.value)}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            placeholder="https://your-app.com/settings"
            disabled={submitting}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Where GitHub sends the one-time manifest code so Neura can store
            the App credentials.
          </p>
        </div>
        <div>
          <label className="block text-sm font-medium mb-1">
            Webhook URL
          </label>
          <input
            type="url"
            value={hookUrl}
            onChange={(e) => setHookUrl(e.target.value)}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm"
            placeholder="https://your-api.com/webhook/github"
            disabled={submitting}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Public endpoint GitHub will call for repository events.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            onClick={handleRegister}
            disabled={
              submitting ||
              !name.trim() ||
              !homepageUrl.trim() ||
              !redirectUrl.trim() ||
              !hookUrl.trim()
            }
            size="sm"
          >
            {submitting ? "Redirecting..." : "Register GitHub App on GitHub"}
          </Button>
          {config?.configured && reRegistering && (
            <button
              type="button"
              className="text-xs text-muted-foreground underline"
              onClick={() => setReRegistering(false)}
              disabled={submitting}
            >
              Cancel
            </button>
          )}
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </div>
    </div>
  );
}

// Backwards-compatible alias so existing imports of `GitHubOAuthSetupWizard`
// can be swapped without touching every caller.
export { GitHubAppSetupWizard as GitHubOAuthSetupWizard };
