"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { GitHubConnectButton } from "@/components/github/connect-button";
import { PageHeader } from "@/components/page-header";
import { GitHubUserConnectionPanel } from "@/components/settings/github-user-connection";
import { IdentityConnectPanel } from "@/components/settings/identity-connect";
import { Button } from "@/components/ui/button";
import {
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
      <section className="space-y-3">
        <h2 className="font-heading text-h5 text-foreground">GitHub App</h2>
        <div className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
          <div className="flex items-start justify-between gap-4 p-5">
            <p className="max-w-xl text-body-sm text-muted-foreground">
              Install the GitHub App so Neura can read repository contents.
            </p>
            <div className="shrink-0">
              <GitHubConnectButton key={githubKey} />
            </div>
          </div>
          <div className="space-y-2 p-5">
            <h3 className="font-heading text-h6 text-foreground">Available Repositories</h3>
            <GitHubReposList />
          </div>
        </div>
      </section>
    </>
  );
}

export default function SettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-8">
      <PageHeader
        title="Settings"
        description="Accounts, integrations, and the tokens agents use to call Neura."
      />

      <section className="space-y-3">
        <h2 className="font-heading text-h5 text-foreground">Connections</h2>
        <div className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
          <div className="p-5">
            <IdentityConnectPanel />
          </div>
          <div className="p-5">
            <GitHubUserConnectionPanel />
          </div>
          <div className="space-y-2 p-5">
            <h3 className="text-sm font-medium text-foreground">Slack channels</h3>
            <p className="text-body-sm text-muted-foreground">
              Channels the Neura bot can post to in your workspace.
            </p>
            <SlackChannelsList />
          </div>
        </div>
      </section>

      <Suspense>
        <GitHubConnectionPanel />
      </Suspense>

      <section className="space-y-3">
        <h2 className="font-heading text-h5 text-foreground">API Access</h2>
        <div className="space-y-3 rounded-lg border border-border bg-bg-surface p-5">
          <h3 className="font-heading text-h6 text-foreground">Personal API tokens</h3>
          <p className="text-body-sm text-muted-foreground">
            Mint or revoke personal tokens used by the Neura REST API and
            hosted MCP servers (agent-workbench, docs, todo). You can keep
            several at once — one per laptop, agent, or CI job.
          </p>
          <Button variant="outline" size="sm" render={<Link href="/settings/api-keys" />}>
            Manage API keys
          </Button>
        </div>
      </section>

    </div>
  );
}
