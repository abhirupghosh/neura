"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { ChevronDown, ExternalLink, Plus, Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  getGitHubAppInstallUrl,
  listGitHubAppInstallations,
} from "@/lib/api";
import {
  buildGithubInstallSettingsUrl,
  SWR_KEY_GITHUB_APP_INSTALLATIONS,
  type GhAccountType,
} from "@/lib/github";
import type { GitHubAppInstallation } from "@/lib/types";

export function GitHubConnectButton() {
  const { data: installations, isLoading } = useSWR<GitHubAppInstallation[]>(
    SWR_KEY_GITHUB_APP_INSTALLATIONS,
    listGitHubAppInstallations
  );
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState("");

  const list = installations ?? [];
  const primary = list.find((i) => i.is_primary) ?? list[0] ?? null;
  const others = list.filter((i) => i.id !== primary?.id);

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

  if (isLoading) {
    return (
      <div className="text-sm text-muted-foreground">
        Checking installations...
      </div>
    );
  }

  if (!primary) {
    return (
      <div className="space-y-2">
        <Button onClick={handleInstall} size="sm" disabled={installing}>
          {installing ? "Redirecting..." : "Connect GitHub"}
        </Button>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <div className="flex items-center gap-2">
          <div className="h-2 w-2 rounded-full bg-green-500" />
          <span className="text-sm">
            Installed on{" "}
            <span className="font-medium">{primary.account_login}</span>
            {primary.account_type === "Organization" && (
              <span className="ml-1 text-xs text-muted-foreground">(org)</span>
            )}
          </span>
        </div>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm">
              <ChevronDown className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-64">
            {others.length > 0 && (
              <>
                <DropdownMenuLabel className="text-xs">
                  Other installations
                </DropdownMenuLabel>
                {others.map((inst) => (
                  <DropdownMenuItem key={inst.id} disabled>
                    <span className="truncate">{inst.account_login}</span>
                    {inst.account_type === "Organization" && (
                      <span className="ml-1 text-xs text-muted-foreground">
                        (org)
                      </span>
                    )}
                  </DropdownMenuItem>
                ))}
                <DropdownMenuSeparator />
              </>
            )}
            <DropdownMenuItem onSelect={handleInstall}>
              <Plus className="mr-2 h-4 w-4" />
              Add another installation
            </DropdownMenuItem>
            <DropdownMenuItem asChild>
              <Link href="/settings/github/installations">
                <Settings className="mr-2 h-4 w-4" />
                Manage installations
              </Link>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <a
                href={buildGithubInstallSettingsUrl(
                  primary.account_login,
                  primary.account_type as GhAccountType
                )}
                target="_blank"
                rel="noopener noreferrer"
              >
                <ExternalLink className="mr-2 h-4 w-4" />
                Manage on GitHub
              </a>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
    </div>
  );
}
