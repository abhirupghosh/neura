/**
 * Small formatting helpers shared across the ``/automations`` UI.
 *
 * Kept side-effect free so the unit tests can mount components without
 * touching SWR or the proxy.
 */

import type { AutomationModelConfig } from "@/types/automations";

/** "5m ago", "in 3h", "2d ago" — short relative time. */
export function formatRelative(date: Date): string {
  const diffMs = Date.now() - date.getTime();
  const past = diffMs >= 0;
  const abs = Math.abs(diffMs);
  const minutes = Math.floor(abs / (1000 * 60));
  if (minutes < 1) return past ? "just now" : "in a moment";
  if (minutes < 60) return past ? `${minutes}m ago` : `in ${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return past ? `${hours}h ago` : `in ${hours}h`;
  const days = Math.floor(hours / 24);
  if (days < 7) return past ? `${days}d ago` : `in ${days}d`;
  return date.toLocaleDateString();
}

/**
 * Best-effort "model_id" extraction from the ``model_config`` blob. The
 * server validates this is a dict, but the runtime type is opaque, so
 * we defensively check shape. Falls back to a friendly placeholder.
 */
export function formatModelLabel(
  cfg: Record<string, unknown> | AutomationModelConfig | null | undefined,
): string {
  if (!cfg || typeof cfg !== "object") return "—";
  const modelId = (cfg as Record<string, unknown>)["model_id"];
  if (typeof modelId === "string" && modelId) {
    // ``provider/model-name`` — drop the provider prefix to fit the row.
    const idx = modelId.indexOf("/");
    return idx === -1 ? modelId : modelId.slice(idx + 1);
  }
  const provider = (cfg as Record<string, unknown>)["provider"];
  return typeof provider === "string" && provider ? provider : "—";
}

/**
 * Render a five-field crontab in a more scannable shape. Doesn't try to
 * be a full croniter — the most common cases (daily, weekly) read fine
 * verbatim. The tz is appended in parens.
 */
export function formatCronShort(cron: string, tz: string): string {
  return `${cron} ${tz}`;
}
