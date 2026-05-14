"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { OAuthSetupWizard } from "@/components/linear/oauth-setup-wizard";
import { ConnectButton } from "@/components/linear/connect-button";
import { SlackOAuthSetupWizard } from "@/components/slack/oauth-setup-wizard";
import { SlackConnectButton } from "@/components/slack/connect-button";
import { GitHubAppSetupWizard } from "@/components/github/app-setup-wizard";
import { GitHubConnectButton } from "@/components/github/connect-button";
import { DevinConnectButton } from "@/components/devin/connect-button";
import {
  LinearTeamsList,
  GitHubReposList,
  SlackChannelsList,
} from "@/components/settings/integration-resources";

function LinearToast({ onConnected }: { onConnected?: () => void }) {
  const searchParams = useSearchParams();
  const [toast, setToast] = useState<{ type: "success" | "error"; message: string } | null>(null);

  useEffect(() => {
    const linear = searchParams.get("linear");
    if (linear === "confirm") {
      const oauthCode = searchParams.get("oauth_code");
      if (oauthCode) {
        fetch("/api/proxy/linear/oauth/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ oauth_code: oauthCode }),
        })
          .then(async (res) => {
            if (!res.ok) throw new Error(await res.text().catch(() => "Confirmation failed"));
            setToast({ type: "success", message: "Linear account connected successfully." });
            onConnected?.();
          })
          .catch((err) => {
            setToast({ type: "error", message: err.message });
          });
      }
    } else if (linear === "connected") {
      queueMicrotask(() => {
        setToast({ type: "success", message: "Linear account connected successfully." });
        onConnected?.();
      });
    } else if (linear === "error") {
      const msg = searchParams.get("message") || "Connection failed";
      queueMicrotask(() => setToast({ type: "error", message: msg }));
    }
  }, [onConnected, searchParams]);

  if (!toast) return null;

  return (
    <div
      className={`rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "bg-green-50 text-green-800 border border-green-200"
          : "bg-red-50 text-red-800 border border-red-200"
      }`}
    >
      {toast.message}
      <button
        className="ml-4 underline text-xs"
        onClick={() => setToast(null)}
      >
        dismiss
      </button>
    </div>
  );
}

function GitHubAppToast({ onConnected }: { onConnected?: () => void }) {
  const searchParams = useSearchParams();
  const [toast, setToast] = useState<{ type: "success" | "error"; message: string } | null>(null);

  useEffect(() => {
    const status = searchParams.get("github_app");
    if (status === "registered") {
      setToast({
        type: "success",
        message: "GitHub App registered successfully.",
      });
      onConnected?.();
    } else if (status === "installed") {
      const account = searchParams.get("account_login");
      setToast({
        type: "success",
        message: account
          ? `GitHub App installed on ${account}.`
          : "GitHub App installed successfully.",
      });
      onConnected?.();
    } else if (status === "error") {
      const msg = searchParams.get("message") || "GitHub App setup failed";
      setToast({ type: "error", message: msg });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Auto-dismiss after 5s on success
  useEffect(() => {
    if (toast?.type === "success") {
      const t = setTimeout(() => setToast(null), 5000);
      return () => clearTimeout(t);
    }
  }, [toast]);

  if (!toast) return null;

  return (
    <div
      className={`rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "bg-green-50 text-green-800 border border-green-200"
          : "bg-red-50 text-red-800 border border-red-200"
      }`}
    >
      {toast.message}
      <button
        className="ml-4 underline text-xs"
        onClick={() => setToast(null)}
      >
        dismiss
      </button>
    </div>
  );
}

function SlackToast({ onConnected }: { onConnected?: () => void }) {
  const searchParams = useSearchParams();
  const [toast, setToast] = useState<{ type: "success" | "error"; message: string } | null>(null);

  useEffect(() => {
    const slack = searchParams.get("slack");
    if (slack === "confirm") {
      const oauthCode = searchParams.get("oauth_code");
      if (oauthCode) {
        fetch("/api/proxy/slack/oauth/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ oauth_code: oauthCode }),
        })
          .then(async (res) => {
            if (!res.ok) throw new Error(await res.text().catch(() => "Confirmation failed"));
            setToast({ type: "success", message: "Slack workspace connected successfully." });
            onConnected?.();
          })
          .catch((err) => {
            setToast({ type: "error", message: err.message });
          });
      }
    } else if (slack === "connected") {
      queueMicrotask(() => {
        setToast({ type: "success", message: "Slack workspace connected successfully." });
        onConnected?.();
      });
    } else if (slack === "error") {
      const msg = searchParams.get("message") || "Connection failed";
      queueMicrotask(() => setToast({ type: "error", message: msg }));
    }
  }, [onConnected, searchParams]);

  if (!toast) return null;

  return (
    <div
      className={`rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "bg-green-50 text-green-800 border border-green-200"
          : "bg-red-50 text-red-800 border border-red-200"
      }`}
    >
      {toast.message}
      <button
        className="ml-4 underline text-xs"
        onClick={() => setToast(null)}
      >
        dismiss
      </button>
    </div>
  );
}

export default function SettingsPage() {
  const [linearKey, setLinearKey] = useState(0);
  const [slackKey, setSlackKey] = useState(0);
  const [githubKey, setGithubKey] = useState(0);
  const handleLinearConnected = useCallback(() => setLinearKey((k) => k + 1), []);
  const handleSlackConnected = useCallback(() => setSlackKey((k) => k + 1), []);
  const handleGitHubConnected = useCallback(() => setGithubKey((k) => k + 1), []);

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold">Settings</h1>

      <Suspense>
        <LinearToast onConnected={handleLinearConnected} />
      </Suspense>
      <Suspense>
        <SlackToast onConnected={handleSlackConnected} />
      </Suspense>
      <Suspense>
        <GitHubAppToast onConnected={handleGitHubConnected} />
      </Suspense>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Linear Integration</h2>
        <div className="rounded-lg border p-6 space-y-6">
          <div>
            <h3 className="text-sm font-medium mb-2">Your Connection</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              Connect your Linear account to sync issues and track work.
            </p>
            <ConnectButton key={linearKey} />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Available Teams</h3>
            <LinearTeamsList />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Admin Configuration</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              OAuth app credentials for this Neura instance.
            </p>
            <OAuthSetupWizard />
          </div>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Slack Integration</h2>
        <div className="rounded-lg border p-6 space-y-6">
          <div>
            <h3 className="text-sm font-medium mb-2">Your Connection</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              Connect your Slack workspace so Neura can communicate with your team.
            </p>
            <SlackConnectButton key={slackKey} />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Available Channels</h3>
            <SlackChannelsList />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Admin Configuration</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              OAuth app credentials for this Neura instance.
            </p>
            <SlackOAuthSetupWizard />
          </div>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">GitHub Integration</h2>
        <div className="rounded-lg border p-6 space-y-6">
          <div>
            <h3 className="text-sm font-medium mb-2">Your Connection</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              Connect your GitHub account to access repository contents.
            </p>
            <GitHubConnectButton key={githubKey} />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Available Repositories</h3>
            <GitHubReposList />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Admin Configuration</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              GitHub App registration for this Neura instance.
            </p>
            <GitHubAppSetupWizard />
          </div>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">API Access</h2>
        <div className="rounded-lg border p-6 space-y-3">
          <h3 className="text-sm font-medium">Personal API token</h3>
          <p className="text-sm text-muted-foreground">
            Mint, rotate, or revoke the token used by the Neura REST API and the
            design-system MCP server.
          </p>
          <Link
            href="/settings/api-keys"
            className="inline-flex items-center text-sm underline underline-offset-2"
          >
            Manage API keys →
          </Link>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Devin Integration</h2>
        <div className="rounded-lg border p-6">
          <h3 className="text-sm font-medium mb-2">Your Connection</h3>
          <p className="mb-3 text-sm text-muted-foreground">
            Connect your Devin API key to create sessions and manage AI coding tasks.
          </p>
          <DevinConnectButton />
        </div>
      </section>
    </div>
  );
}
