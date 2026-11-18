/**
 * Small, quiet glyphs shared by the Reviews screens: severity chips, the
 * security shield, keycaps, and the merge-status icon. Color is reserved for
 * status (danger for blocking levels, success for ready).
 */
import {
  CheckCircle2,
  CircleSlash,
  LoaderCircle,
  ShieldAlert,
  XCircle,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { VerdictKind } from "@/lib/reviews/verdict";

export function severityClass(severity: string): string {
  if (severity === "P0" || severity === "P1") {
    return "border-surface-error-border bg-surface-error text-surface-error-foreground";
  }
  if (severity === "P2") {
    return "border-surface-warning-border bg-surface-warning text-surface-warning-foreground";
  }
  return "border-border bg-muted text-muted-foreground";
}

export function SeverityChip({ severity, className }: { severity: string; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-4 shrink-0 items-center rounded border px-1 font-mono text-[10px] leading-none font-medium",
        severityClass(severity),
        className
      )}
    >
      {severity}
    </span>
  );
}

export function SecurityShield({ category }: { category: string | null | undefined }) {
  if (category !== "security") return null;
  return (
    <ShieldAlert
      className="size-3.5 shrink-0 text-text-danger"
      aria-label="Security"
      data-testid="review-security-shield"
    />
  );
}

export function Keycap({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <kbd
      className={cn(
        "inline-flex h-5 min-w-5 items-center justify-center rounded border border-border bg-muted px-1 font-mono text-[10px] leading-none text-foreground",
        className
      )}
    >
      {children}
    </kbd>
  );
}

const VERDICT_ICON: Record<VerdictKind, { Icon: typeof XCircle; className: string }> = {
  blocked: { Icon: XCircle, className: "text-text-danger" },
  ready: { Icon: CheckCircle2, className: "text-surface-success-foreground" },
  reviewing: { Icon: LoaderCircle, className: "animate-spin text-muted-foreground motion-reduce:animate-none" },
  unreviewed: { Icon: CircleSlash, className: "text-muted-foreground" },
};

export function VerdictIcon({ kind, className }: { kind: VerdictKind; className?: string }) {
  const { Icon, className: tone } = VERDICT_ICON[kind];
  return <Icon className={cn("size-4 shrink-0", tone, className)} aria-hidden />;
}

export function verdictTextClass(kind: VerdictKind): string {
  if (kind === "blocked") return "text-text-danger";
  if (kind === "ready") return "text-surface-success-foreground";
  return "text-muted-foreground";
}
