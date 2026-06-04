import type { DatabaseFieldDefinition } from "@/lib/api/database-views";

const USD_INTEGER_FORMATTER = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

const USD_DECIMAL_FORMATTER = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 2,
});

export function formatFieldValue(field: DatabaseFieldDefinition, value: unknown): string {
  if (field.value_type === "currency" && typeof value === "number") return formatCurrency(value);
  if (field.value_type === "duration" && typeof value === "number") return formatDuration(value);
  return formatValue(value);
}

export function formatValue(value: unknown): string {
  if (value == null || value === "") return "-";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string") {
    if (/^\d{4}-\d{2}-\d{2}T/.test(value)) {
      const date = new Date(value);
      if (!Number.isNaN(date.getTime())) return date.toLocaleString();
    }
    return value;
  }
  if (Array.isArray(value)) return value.filter(Boolean).join(", ") || "-";
  return JSON.stringify(value);
}

export function formatCurrency(value: number): string {
  return (value >= 10 ? USD_INTEGER_FORMATTER : USD_DECIMAL_FORMATTER).format(value);
}

export function formatDuration(value: number): string {
  if (value < 1000) return `${value} ms`;
  const seconds = value / 1000;
  if (seconds < 60) return `${seconds.toFixed(seconds >= 10 ? 0 : 1)} s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return rest ? `${minutes}m ${rest}s` : `${minutes}m`;
}

export function formatResourceFamilyLabel(value: string): string {
  if (value === "common") return "Common";
  return value
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
