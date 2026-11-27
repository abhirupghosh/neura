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
      <div className="divide-y divide-foreground/70">
        <div className="flex flex-col items-start gap-3 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium text-foreground">GitHub App</div>
            <p className="text-sm text-muted-foreground">
              Install it so Neura can read repository contents.
            </p>
          </div>
          <div className="shrink-0">
            <GitHubConnectButton key={githubKey} />
          </div>
        </div>
        <div className="py-3">
          <div className="text-sm font-medium text-foreground">Repositories</div>
          <GitHubReposList />
        </div>
      </div>
    </>
  );
}

export default function SettingsPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6">
      <PageHeader
        title="Settings"
        description="Accounts, integrations, and the tokens agents use to call Neura."
      />

      <div className="divide-y divide-foreground/70 rounded-lg border border-foreground/70 bg-card px-3">
        <IdentityConnectPanel />
        <div className="py-3">
          <GitHubUserConnectionPanel />
        </div>
        <div className="py-3">
          <SlackChannelsList />
        </div>
        <Suspense>
          <GitHubConnectionPanel />
        </Suspense>
      </div>
      <div className="flex flex-col items-start gap-3 rounded-lg border border-foreground/70 bg-card px-3 py-3 sm:flex-row sm:items-center">
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium text-foreground">Personal API tokens</div>
          <p className="text-sm text-muted-foreground">
            For the REST API and hosted MCP servers.
          </p>
        </div>
        <Button
          variant="outline-strong"
          className="shrink-0"
          render={<Link href="/settings/api-keys" />}
        >
          Manage API keys
        </Button>
      </div>
    </div>
  );
}
