"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { GitHubConnectButton } from "@/components/github/connect-button";
import {
  LinearTeamsList,
  GitHubReposList,
  SlackChannelsList,
} from "@/components/settings/integration-resources";

function GitHubAppToast() {
  const searchParams = useSearchParams();
  const [dismissed, setDismissed] = useState(false);
  const toast = useMemo(() => {
    if (dismissed) return null;
    const status = searchParams.get("github_app");
    if (status === "registered") {
      return {
        type: "success" as const,
        message: "GitHub App registered successfully.",
      };
    }
    if (status === "installed") {
      const account = searchParams.get("account_login");
      return {
        type: "success" as const,
        message: account
          ? `GitHub App installed on ${account}.`
          : "GitHub App installed successfully.",
      };
    }
    if (status === "error") {
      const msg = searchParams.get("message") || "GitHub App setup failed";
      return { type: "error" as const, message: msg };
    }
    return null;
  }, [dismissed, searchParams]);

  // Auto-dismiss after 5s on success
  useEffect(() => {
    if (toast?.type === "success") {
      const t = setTimeout(() => setDismissed(true), 5000);
      return () => clearTimeout(t);
    }
  }, [toast]);

  if (!toast) return null;

  return (
    <div
      className={`rounded-md p-4 text-sm ${
        toast.type === "success"
          ? "bg-surface-success text-surface-success-foreground border border-surface-success-border"
          : "bg-surface-error text-surface-error-foreground border border-surface-error-border"
      }`}
    >
      {toast.message}
      <button type="button"
        className="ml-4 underline text-xs"
        onClick={() => setDismissed(true)}
      >
        dismiss
      </button>
    </div>
  );
}

function GitHubConnectionPanel() {
  const searchParams = useSearchParams();
  const githubKey = useMemo(() => {
    const status = searchParams.get("github_app");
    if (status === "registered" || status === "installed") {
      return searchParams.toString();
    }
    return "default";
  }, [searchParams]);

  return (
    <>
      <GitHubAppToast key={githubKey} />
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
        </div>
      </section>
    </>
  );
}

export default function SettingsPage() {
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold">Settings</h1>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Linear Integration</h2>
        <div className="rounded-lg border p-6 space-y-6">
          <div>
            <h3 className="text-sm font-medium mb-2">Available Teams</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              Neura syncs Linear issues using the org-wide Linear API key.
            </p>
            <LinearTeamsList />
          </div>
        </div>
      </section>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Slack Integration</h2>
        <div className="rounded-lg border p-6 space-y-6">
          <div>
            <h3 className="text-sm font-medium mb-2">Available Channels</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              Channels the Neura bot can post to in your workspace.
            </p>
            <SlackChannelsList />
          </div>
        </div>
      </section>

      <Suspense>
        <GitHubConnectionPanel />
      </Suspense>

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

    </div>
  );
}
