export type GhAccountType = "User" | "Organization";

export function formatGitHubAppInstallError(err: unknown): string {
  const message = err instanceof Error ? err.message : "";
  let detail = message;

  try {
    const parsed = JSON.parse(message) as { detail?: unknown };
    if (typeof parsed.detail === "string") {
      detail = parsed.detail;
    }
  } catch {
    // The proxy sometimes returns plain text instead of a JSON error body.
  }

  if (detail.includes("GitHub App is not configured")) {
    return "GitHub App is not configured for this Neura instance yet. Ask an admin to register it in Admin Configuration.";
  }

  return detail || "Failed to start installation";
}

export function buildGithubInstallSettingsUrl(
  login: string,
  type: GhAccountType,
  installationId?: number
): string {
  const base =
    type === "Organization"
      ? `https://github.com/organizations/${login}/settings/installations`
      : "https://github.com/settings/installations";
  return installationId !== undefined ? `${base}/${installationId}` : base;
}

export const SWR_KEY_GITHUB_APP_INSTALLATIONS = "github-app-installations";
