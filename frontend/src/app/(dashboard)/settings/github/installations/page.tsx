"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import {
  ArrowLeft,
  Building2,
  ExternalLink,
  Loader2,
  Plus,
  Trash2,
  User,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  getGitHubAppInstallUrl,
  listGitHubAppInstallations,
  setPrimaryGitHubAppInstallation,
  unlinkGitHubAppInstallation,
} from "@/lib/api";
import {
  buildGithubInstallSettingsUrl,
  SWR_KEY_GITHUB_APP_INSTALLATIONS,
  type GhAccountType,
} from "@/lib/github";
import type { GitHubAppInstallation } from "@/lib/types";

function AccountIcon({ type }: { type: GhAccountType }) {
  if (type === "Organization") {
    return <Building2 className="h-4 w-4 text-muted-foreground" />;
  }
  return <User className="h-4 w-4 text-muted-foreground" />;
}

export default function GitHubInstallationsPage() {
  const { data: installations = [], isLoading, mutate } = useSWR<
    GitHubAppInstallation[]
  >(SWR_KEY_GITHUB_APP_INSTALLATIONS, listGitHubAppInstallations);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState("");

  const handleSetPrimary = async (inst: GitHubAppInstallation) => {
    if (inst.is_primary) return;
    setBusyId(inst.id);
    setError("");
    try {
      await setPrimaryGitHubAppInstallation(inst.installation_id);
      await mutate();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to set primary");
    } finally {
      setBusyId(null);
    }
  };

  const handleUnlink = async (inst: GitHubAppInstallation) => {
    const confirmed = window.confirm(
      `Unlink the installation on ${inst.account_login}?\n\n` +
        "This only removes it from Neura. To fully revoke access, " +
        "uninstall the GitHub App on GitHub."
    );
    if (!confirmed) return;
    setBusyId(inst.id);
    setError("");
    try {
      await unlinkGitHubAppInstallation(inst.installation_id);
      await mutate();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to unlink");
    } finally {
      setBusyId(null);
    }
  };

  const handleInstall = async () => {
    setError("");
    setInstalling(true);
    try {
      const { install_url } = await getGitHubAppInstallUrl();
      window.location.href = install_url;
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to start installation"
      );
      setInstalling(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <Link
          href="/settings"
          className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Settings
        </Link>
        <div className="flex items-center justify-between">
          <h1 className="text-2xl font-bold">GitHub Installations</h1>
          <Button onClick={handleInstall} size="sm" disabled={installing}>
            <Plus className="mr-1 h-4 w-4" />
            {installing ? "Redirecting..." : "Install on another account"}
          </Button>
        </div>
        <p className="text-sm text-muted-foreground">
          Manage which GitHub accounts and organizations Neura is installed on.
          Mark one installation as primary — Neura uses it by default when
          accessing repositories.
        </p>
      </div>

      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/30 dark:text-red-200">
          {error}
        </div>
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 rounded-md border p-4 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          Loading installations...
        </div>
      ) : installations.length === 0 ? (
        <div className="rounded-md border p-6 text-center text-sm text-muted-foreground">
          <p className="mb-3">No GitHub installations linked yet.</p>
          <Button onClick={handleInstall} size="sm" disabled={installing}>
            <Plus className="mr-1 h-4 w-4" />
            Install GitHub App
          </Button>
        </div>
      ) : (
        <div className="rounded-md border divide-y">
          {installations.map((inst) => (
            <div
              key={inst.id}
              className="flex items-center justify-between gap-4 px-4 py-3"
            >
              <div className="flex items-center gap-3 min-w-0">
                <AccountIcon type={inst.account_type as GhAccountType} />
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <a
                      href={`https://github.com/${inst.account_login}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-medium truncate hover:underline"
                    >
                      {inst.account_login}
                    </a>
                    <span className="text-xs text-muted-foreground">
                      {inst.account_type}
                    </span>
                    {inst.suspended_at && (
                      <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900 dark:bg-amber-900/30 dark:text-amber-200">
                        suspended
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {inst.repository_selection === "all"
                      ? "All repositories"
                      : "Selected repositories"}
                    {" · "}
                    Installation #{inst.installation_id}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <label className="flex items-center gap-1.5 text-xs cursor-pointer">
                  <input
                    type="radio"
                    name="primary-installation"
                    checked={inst.is_primary}
                    onChange={() => handleSetPrimary(inst)}
                    disabled={busyId === inst.id}
                    className="cursor-pointer"
                  />
                  <span
                    className={
                      inst.is_primary
                        ? "font-medium text-foreground"
                        : "text-muted-foreground"
                    }
                  >
                    Primary
                  </span>
                </label>
                <a
                  href={buildGithubInstallSettingsUrl(
                    inst.account_login,
                    inst.account_type as GhAccountType,
                    inst.installation_id
                  )}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center justify-center rounded-md p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                  title="Manage on GitHub"
                >
                  <ExternalLink className="h-4 w-4" />
                </a>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => handleUnlink(inst)}
                  disabled={busyId === inst.id}
                  title="Unlink from Neura"
                >
                  {busyId === inst.id ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Trash2 className="h-4 w-4" />
                  )}
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      <p className="text-xs text-muted-foreground">
        Removing an installation here only unlinks it from Neura. To fully
        revoke access, uninstall the GitHub App on GitHub itself.
      </p>
    </div>
  );
}
