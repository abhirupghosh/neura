"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { OAuthSetupWizard } from "@/components/linear/oauth-setup-wizard";
import { ConnectButton } from "@/components/linear/connect-button";
import { SlackOAuthSetupWizard } from "@/components/slack/oauth-setup-wizard";
import { SlackConnectButton } from "@/components/slack/connect-button";
import { GitHubOAuthSetupWizard } from "@/components/github/oauth-setup-wizard";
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
      setToast({ type: "success", message: "Linear account connected successfully." });
      onConnected?.();
    } else if (linear === "error") {
      const msg = searchParams.get("message") || "Connection failed";
      setToast({ type: "error", message: msg });
    }
  }, [searchParams]);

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

function GitHubToast({ onConnected }: { onConnected?: () => void }) {
  const searchParams = useSearchParams();
  const [toast, setToast] = useState<{ type: "success" | "error"; message: string } | null>(null);

  useEffect(() => {
    const github = searchParams.get("github");
    if (github === "confirm") {
      const oauthCode = searchParams.get("oauth_code");
      if (oauthCode) {
        fetch("/api/proxy/github/oauth/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ oauth_code: oauthCode }),
        })
          .then(async (res) => {
            if (!res.ok) throw new Error(await res.text().catch(() => "Confirmation failed"));
            setToast({ type: "success", message: "GitHub account connected successfully." });
            onConnected?.();
          })
          .catch((err) => {
            setToast({ type: "error", message: err.message });
          });
      }
    } else if (github === "connected") {
      setToast({ type: "success", message: "GitHub account connected successfully." });
      onConnected?.();
    } else if (github === "error") {
      const msg = searchParams.get("message") || "Connection failed";
      setToast({ type: "error", message: msg });
    }
  }, [searchParams]);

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
      setToast({ type: "success", message: "Slack workspace connected successfully." });
      onConnected?.();
    } else if (slack === "error") {
      const msg = searchParams.get("message") || "Connection failed";
      setToast({ type: "error", message: msg });
    }
  }, [searchParams]);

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

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold">Settings</h1>

      <Suspense>
        <LinearToast onConnected={() => setLinearKey((k) => k + 1)} />
      </Suspense>
      <Suspense>
        <SlackToast onConnected={() => setSlackKey((k) => k + 1)} />
      </Suspense>
      <Suspense>
        <GitHubToast onConnected={() => setGithubKey((k) => k + 1)} />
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
              GitHub OAuth App credentials for this Neura instance.
            </p>
            <GitHubOAuthSetupWizard />
          </div>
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
