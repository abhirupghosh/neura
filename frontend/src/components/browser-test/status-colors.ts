export const BROWSER_TEST_STATUS_COLOR: Record<string, string> = {
  passed: "bg-surface-success text-surface-success-foreground",
  failed: "bg-surface-error text-surface-error-foreground",
  errored: "bg-surface-error text-surface-error-foreground",
  running: "bg-surface-info text-surface-info-foreground",
  pending: "bg-surface-warning text-surface-warning-foreground",
  cancelled: "bg-muted text-muted-foreground",
};
