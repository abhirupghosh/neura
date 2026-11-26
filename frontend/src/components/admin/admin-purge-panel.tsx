"use client";

import { AlertTriangle, Eye, Monitor, ShieldCheck } from "lucide-react";
import { type FormEvent, useMemo, useReducer, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useIsMobile } from "@/hooks/use-is-mobile";
import { executeAdminPurge, previewAdminPurge } from "@/lib/api";
import type {
  AdminPurgeExecuteResponse,
  AdminPurgeImpact,
  AdminPurgeLegalBasis,
  AdminPurgeMode,
  AdminPurgePreviewResponse,
} from "@/lib/types";

const LEGAL_BASIS_OPTIONS: Array<{ value: AdminPurgeLegalBasis; label: string }> = [
  { value: "gdpr_erasure_request", label: "GDPR erasure request" },
  { value: "user_privacy_request", label: "User privacy request" },
  { value: "security_incident", label: "Security incident" },
  { value: "internal_test", label: "Internal test" },
  { value: "other", label: "Other" },
];

const MODE_LABELS: Record<AdminPurgeMode, string> = {
  crypto_shred: "Crypto-shred",
  tombstone: "Tombstone",
  both: "Both",
};

const IMPACT_ITEMS: Array<{ key: keyof AdminPurgeImpact; label: string }> = [
  { key: "entity_count", label: "Entities" },
  { key: "edge_count", label: "Edges" },
  { key: "audit_count", label: "Audit rows" },
  { key: "projection_count", label: "Projection caches" },
  { key: "embedding_count", label: "Embedding rows" },
  { key: "redaction_count", label: "Prior redactions" },
];

// ---------------------------------------------------------------------------
// Async-operation state machine (preview + execute results, loading flags, error)
// ---------------------------------------------------------------------------

type AsyncState = {
  preview: AdminPurgePreviewResponse | null;
  executeResult: AdminPurgeExecuteResponse | null;
  isPreviewing: boolean;
  isExecuting: boolean;
  error: string | null;
};

type AsyncAction =
  | { type: "PREVIEW_START" }
  | { type: "PREVIEW_SUCCESS"; payload: AdminPurgePreviewResponse }
  | { type: "PREVIEW_FAILURE"; payload: string }
  | { type: "EXECUTE_START" }
  | { type: "EXECUTE_SUCCESS"; payload: AdminPurgeExecuteResponse }
  | { type: "EXECUTE_FAILURE"; payload: string };

const initialAsyncState: AsyncState = {
  preview: null,
  executeResult: null,
  isPreviewing: false,
  isExecuting: false,
  error: null,
};

function asyncReducer(state: AsyncState, action: AsyncAction): AsyncState {
  switch (action.type) {
    case "PREVIEW_START":
      return { ...state, isPreviewing: true, error: null, executeResult: null };
    case "PREVIEW_SUCCESS":
      return { ...state, isPreviewing: false, preview: action.payload };
    case "PREVIEW_FAILURE":
      return { ...state, isPreviewing: false, preview: null, error: action.payload };
    case "EXECUTE_START":
      return { ...state, isExecuting: true, error: null };
    case "EXECUTE_SUCCESS":
      return { ...state, isExecuting: false, executeResult: action.payload };
    case "EXECUTE_FAILURE":
      return { ...state, isExecuting: false, error: action.payload };
  }
}

// ---------------------------------------------------------------------------

export function AdminPurgePanel() {
  const isMobile = useIsMobile();
  if (isMobile) {
    return (
      <div
        data-testid="admin-purge-mobile-block"
        className="mx-auto flex w-full max-w-md flex-col gap-4 rounded-lg border border-border bg-muted/30 p-6 text-sm text-muted-foreground"
      >
        <div className="flex items-center gap-2 text-foreground">
          <Monitor className="size-5" aria-hidden />
          <h1 className="text-base font-semibold">Open on desktop</h1>
        </div>
        <p>
          Admin purge is a destructive, audit-logged action that requires the full
          preview-confirm-execute flow. To prevent mistakes from a phone, this surface
          is desktop-only.
        </p>
        <p>
          Re-open <span className="font-mono text-foreground">/admin/purge</span> on a
          screen at least 768px wide.
        </p>
      </div>
    );
  }
  return <AdminPurgePanelInner />;
}

function AdminPurgePanelInner() {
  const [userId, setUserId] = useState("");
  const [mode, setMode] = useState<AdminPurgeMode>("both");
  const [legalBasis, setLegalBasis] =
    useState<AdminPurgeLegalBasis>("gdpr_erasure_request");
  const [legalBasisText, setLegalBasisText] = useState("");
  const [confirmEmail, setConfirmEmail] = useState("");
  const [adminPassword, setAdminPassword] = useState("");

  const [asyncState, dispatch] = useReducer(asyncReducer, initialAsyncState);
  const { preview, executeResult, isPreviewing, isExecuting, error } = asyncState;

  const executeEnabled = useMemo(() => {
    if (!preview) return false;
    return (
      confirmEmail.trim().toLowerCase() === preview.target_user.email.toLowerCase() &&
      adminPassword.length > 0 &&
      legalBasisText.trim().length > 0
    );
  }, [adminPassword, confirmEmail, legalBasisText, preview]);

  function handlePreviewSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void handlePreview();
  }

  async function handlePreview() {
    dispatch({ type: "PREVIEW_START" });
    try {
      const result = await previewAdminPurge({
        user_id: userId.trim(),
        mode,
        legal_basis: legalBasis,
        legal_basis_text: legalBasisText.trim() || undefined,
      });
      dispatch({ type: "PREVIEW_SUCCESS", payload: result });
      setConfirmEmail("");
      setAdminPassword("");
    } catch (err) {
      dispatch({ type: "PREVIEW_FAILURE", payload: readApiError(err) });
    }
  }

  async function handleExecute() {
    if (!executeEnabled) return;
    dispatch({ type: "EXECUTE_START" });
    try {
      const result = await executeAdminPurge({
        user_id: userId.trim(),
        mode,
        legal_basis: legalBasis,
        legal_basis_text: legalBasisText.trim(),
        confirm_email: confirmEmail.trim(),
        admin_password: adminPassword,
      });
      dispatch({ type: "EXECUTE_SUCCESS", payload: result });
    } catch (err) {
      dispatch({ type: "EXECUTE_FAILURE", payload: readApiError(err) });
    } finally {
      setAdminPassword("");
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6">
      <header className="flex flex-col gap-2">
        <div className="flex items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-normal">Admin Purge</h1>
          <Badge variant="outline">GDPR / right-to-erasure</Badge>
        </div>
        <p className="max-w-3xl text-sm text-muted-foreground">
          Preview purge impact before recording a redaction. Neura does not remove
          source-system data from Slack, Linear, Outlook, or other connected systems.
        </p>
      </header>

      {error ? (
        <div
          role="alert"
          className="rounded-md border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive"
        >
          {error}
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <Card elevation="raised" className="rounded-lg">
          <CardHeader>
            <CardTitle>Preview purge impact</CardTitle>
            <CardDescription>
              Enter the target user, purge mode, and legal basis.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="grid gap-5"
              onSubmit={handlePreviewSubmit}
            >
              <div className="grid gap-2">
                <label className="text-sm font-medium" htmlFor="purge-user">
                  User ID or email
                </label>
                <Input
                  id="purge-user"
                  value={userId}
                  onChange={(event) => setUserId(event.target.value)}
                  placeholder="codex-e2e-123@abhirupghosh.com"
                  autoComplete="off"
                  required
                />
              </div>

              <div className="grid gap-5 md:grid-cols-2">
                <div className="grid gap-2">
                  <label className="text-sm font-medium" htmlFor="purge-mode">
                    Mode
                  </label>
                  <select
                    id="purge-mode"
                    value={mode}
                    onChange={(event) => setMode(event.target.value as AdminPurgeMode)}
                    className="h-9 rounded-md border border-input bg-background px-3 text-sm outline-none transition-colors focus-visible:border-ring focus-visible:ring-3px focus-visible:ring-ring/50"
                  >
                    {Object.entries(MODE_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="grid gap-2">
                  <label className="text-sm font-medium" htmlFor="purge-legal-basis">
                    Legal basis
                  </label>
                  <select
                    id="purge-legal-basis"
                    value={legalBasis}
                    onChange={(event) =>
                      setLegalBasis(event.target.value as AdminPurgeLegalBasis)
                    }
                    className="h-9 rounded-md border border-input bg-background px-3 text-sm outline-none transition-colors focus-visible:border-ring focus-visible:ring-3px focus-visible:ring-ring/50"
                  >
                    {LEGAL_BASIS_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid gap-2">
                <label className="text-sm font-medium" htmlFor="purge-legal-basis-text">
                  Legal basis detail
                </label>
                <Textarea
                  id="purge-legal-basis-text"
                  value={legalBasisText}
                  onChange={(event) => setLegalBasisText(event.target.value)}
                  placeholder="test purge from E2E"
                  rows={4}
                />
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <Button type="submit" disabled={!userId.trim() || isPreviewing}>
                  <Eye className="size-4" />
                  {isPreviewing ? "Previewing" : "Preview impact"}
                </Button>
                {preview ? (
                  <span className="text-sm text-muted-foreground">
                    Preview ready for {preview.target_user.email}
                  </span>
                ) : null}
              </div>
            </form>
          </CardContent>
        </Card>

        <section className="flex flex-col gap-4">
          <div className="rounded-lg border bg-card p-4">
            <div className="mb-3 flex items-center gap-2">
              <ShieldCheck className="size-4 text-primary" />
              <h2 className="text-sm font-semibold">Impact summary</h2>
            </div>
            {preview ? (
              <div className="grid gap-2">
                {IMPACT_ITEMS.map((item) => (
                  <div
                    key={item.key}
                    className="flex items-center justify-between rounded-md border px-3 py-2 text-sm"
                  >
                    <span className="text-muted-foreground">{item.label}</span>
                    <span className="font-medium tabular-nums">
                      {preview.impact[item.key]}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                No preview yet. Run preview to see affected rows.
              </p>
            )}
          </div>

          <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-4">
            <div className="mb-3 flex items-center gap-2">
              <AlertTriangle className="size-4 text-destructive" />
              <h2 className="text-sm font-semibold">Execute purge</h2>
            </div>
            <p className="mb-4 text-sm text-muted-foreground">
              This records a redaction and returns a tombstone reference. Source-system
              deletion must be handled in the source system.
            </p>
            <div className="grid gap-3">
              <div className="grid gap-2">
                <label className="text-sm font-medium" htmlFor="purge-confirm-email">
                  Type target email
                </label>
                <Input
                  id="purge-confirm-email"
                  value={confirmEmail}
                  onChange={(event) => setConfirmEmail(event.target.value)}
                  disabled={!preview}
                  placeholder={preview?.target_user.email ?? "target@abhirupghosh.com"}
                  autoComplete="off"
                />
              </div>
              <div className="grid gap-2">
                <label className="text-sm font-medium" htmlFor="purge-admin-password">
                  Admin password
                </label>
                <Input
                  id="purge-admin-password"
                  value={adminPassword}
                  onChange={(event) => setAdminPassword(event.target.value)}
                  disabled={!preview}
                  type="password"
                  autoComplete="current-password"
                />
              </div>
              <Button
                type="button"
                variant="destructive"
                disabled={!executeEnabled || isExecuting}
                onClick={() => void handleExecute()}
              >
                <AlertTriangle className="size-4" />
                {isExecuting ? "Executing" : "Execute purge"}
              </Button>
            </div>
            {executeResult ? (
              <div className="mt-4 rounded-md border bg-background px-3 py-2 text-sm">
                Redaction recorded:{" "}
                <span className="font-medium">{executeResult.redaction_ref}</span>
              </div>
            ) : null}
          </div>
        </section>
      </div>
    </div>
  );
}

function readApiError(err: unknown): string {
  if (!(err instanceof Error)) return "Request failed.";
  try {
    const parsed = JSON.parse(err.message) as { detail?: unknown; error?: unknown };
    if (typeof parsed.detail === "string") return parsed.detail;
    if (typeof parsed.error === "string") return parsed.error;
  } catch {
    return err.message;
  }
  return err.message;
}
