export type GhAccountType = "User" | "Organization";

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
