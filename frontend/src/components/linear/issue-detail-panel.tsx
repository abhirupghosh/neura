"use client";

import { useEffect, useId, useMemo, useReducer } from "react";
import { ArrowLeft, ExternalLink, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  getLinearIssue,
  getLinearLabels,
  getLinearUsers,
  getLinearWorkflowStates,
  updateLinearIssue,
} from "@/lib/api";
import type {
  LinearIssue,
  LinearIssueSummary,
  LinearLabel,
  LinearUser,
  LinearWorkflowState,
} from "@/lib/types";
import { IssuePriorityIcon } from "./issue-priority-icon";

type IssueDetailSeed = LinearIssue | LinearIssueSummary;

interface IssueDetailPanelProps {
  issue: IssueDetailSeed;
  projectId: string;
  onClose: () => void;
  onUpdate?: () => void;
}

interface ParsedIssueLabel {
  id: string;
  name: string;
  color: string;
}

interface IssueDetailFormState {
  issueData: LinearIssue;
  title: string;
  description: string;
  stateId: string;
  assigneeId: string;
  priority: number;
  selectedLabelIds: string[];
  states: LinearWorkflowState[];
  users: LinearUser[];
  labels: LinearLabel[];
  loadingMetadata: boolean;
  saving: boolean;
  saveError: string | null;
}

type LinearIssueUpdatePayload = Partial<Omit<LinearIssue, "assignee_id">> & {
  assignee_id?: string | null;
  label_ids?: string[];
};

type IssueDetailFormAction =
  | { type: "field"; patch: Partial<IssueDetailFormState> }
  | { type: "load-start"; issue: IssueDetailSeed }
  | {
      type: "load-complete";
      issue: LinearIssue;
      states: LinearWorkflowState[];
      users: LinearUser[];
      labels: LinearLabel[];
    }
  | { type: "toggle-label"; labelId: string }
  | { type: "saving" }
  | { type: "save-complete"; issue: LinearIssue }
  | { type: "save-error"; message: string }
  | { type: "save-idle" };

const PRIORITY_OPTIONS = [
  { value: 0, label: "No priority" },
  { value: 1, label: "Urgent" },
  { value: 2, label: "High" },
  { value: 3, label: "Medium" },
  { value: 4, label: "Low" },
];

function withDescription(issue: IssueDetailSeed): LinearIssue {
  if ("description" in issue) return issue;
  return { ...issue, description: null };
}

function parseIssueLabels(labelsJson?: string | null): ParsedIssueLabel[] {
  if (!labelsJson) return [];
  try {
    return JSON.parse(labelsJson) as ParsedIssueLabel[];
  } catch {
    return [];
  }
}

function issueLabelIds(issue: LinearIssue): string[] {
  return parseIssueLabels(issue.labels_json).map((label) => label.id);
}

function formStateFromIssue(
  issue: LinearIssue,
  patch: Partial<IssueDetailFormState> = {},
): IssueDetailFormState {
  return {
    issueData: issue,
    title: issue.title,
    description: issue.description || "",
    stateId: issue.state_id || "",
    assigneeId: issue.assignee_id || "",
    priority: issue.priority || 0,
    selectedLabelIds: issueLabelIds(issue),
    states: [],
    users: [],
    labels: [],
    loadingMetadata: false,
    saving: false,
    saveError: null,
    ...patch,
  };
}

function issueDetailFormReducer(
  state: IssueDetailFormState,
  action: IssueDetailFormAction,
): IssueDetailFormState {
  switch (action.type) {
    case "field":
      return { ...state, ...action.patch };
    case "load-start":
      return formStateFromIssue(withDescription(action.issue), {
        loadingMetadata: true,
      });
    case "load-complete":
      return formStateFromIssue(action.issue, {
        states: action.states,
        users: action.users,
        labels: action.labels,
      });
    case "toggle-label":
      return {
        ...state,
        selectedLabelIds: state.selectedLabelIds.includes(action.labelId)
          ? state.selectedLabelIds.filter((id) => id !== action.labelId)
          : [...state.selectedLabelIds, action.labelId],
      };
    case "saving":
      return { ...state, saving: true, saveError: null };
    case "save-complete":
      return formStateFromIssue(action.issue, {
        states: state.states,
        users: state.users,
        labels: state.labels,
      });
    case "save-error":
      return { ...state, saving: false, saveError: action.message };
    case "save-idle":
      return { ...state, saving: false };
  }
}

export function IssueDetailPanel({
  issue,
  onClose,
  onUpdate,
}: IssueDetailPanelProps) {
  const [form, dispatchForm] = useReducer(
    issueDetailFormReducer,
    issue,
    (seed) => formStateFromIssue(withDescription(seed)),
  );
  const isMobile = useIsMobile();
  const fieldIdPrefix = useId();
  const ids = useMemo(
    () => ({
      title: `${fieldIdPrefix}-title`,
      state: `${fieldIdPrefix}-state`,
      assignee: `${fieldIdPrefix}-assignee`,
      priority: `${fieldIdPrefix}-priority`,
      description: `${fieldIdPrefix}-description`,
    }),
    [fieldIdPrefix],
  );

  useEffect(() => {
    let cancelled = false;
    const fallbackIssue = withDescription(issue);
    dispatchForm({ type: "load-start", issue });

    Promise.all([
      getLinearIssue(issue.id).catch(() => fallbackIssue),
      issue.team_id
        ? getLinearWorkflowStates(issue.team_id).catch(() => [])
        : Promise.resolve([]),
      issue.team_id ? getLinearUsers(issue.team_id).catch(() => []) : Promise.resolve([]),
      issue.team_id ? getLinearLabels(issue.team_id).catch(() => []) : Promise.resolve([]),
    ]).then(([freshIssue, workflowStates, assignableUsers, availableLabels]) => {
      if (cancelled) return;
      dispatchForm({
        type: "load-complete",
        issue: freshIssue,
        states: workflowStates,
        users: assignableUsers,
        labels: availableLabels,
      });
    });

    return () => {
      cancelled = true;
    };
  }, [issue]);

  const issueLabels = useMemo(
    () => parseIssueLabels(form.issueData.labels_json),
    [form.issueData.labels_json],
  );

  const handleSave = async () => {
    dispatchForm({ type: "saving" });
    try {
      const updatePayload = buildIssueUpdatePayload(form, issueLabels);
      if (Object.keys(updatePayload).length === 0) {
        dispatchForm({ type: "save-idle" });
        return;
      }

      await updateLinearIssue(
        form.issueData.id,
        updatePayload as Partial<LinearIssue>,
      );
      const refreshed = await getLinearIssue(form.issueData.id);
      dispatchForm({ type: "save-complete", issue: refreshed });
      onUpdate?.();
    } catch (err) {
      dispatchForm({
        type: "save-error",
        message: err instanceof Error ? err.message : "Failed to save changes",
      });
    }
  };

  return (
    <div
      className={
        isMobile
          ? "fixed inset-0 z-50 flex"
          : "fixed inset-y-0 right-0 z-50 flex"
      }
      data-testid="issue-detail-panel"
      data-mobile={isMobile ? "true" : "false"}
    >
      {!isMobile && (
        <button
          type="button"
          aria-label="Close issue details"
          className="flex-1 bg-black/20"
          onClick={onClose}
          data-testid="issue-detail-backdrop"
        />
      )}
      <IssueDetailContent
        ids={ids}
        form={form}
        issueLabels={issueLabels}
        isMobile={isMobile}
        onClose={onClose}
        onFieldChange={(patch) => dispatchForm({ type: "field", patch })}
        onSave={handleSave}
        onToggleLabel={(labelId) => dispatchForm({ type: "toggle-label", labelId })}
      />
    </div>
  );
}

function buildIssueUpdatePayload(
  form: IssueDetailFormState,
  issueLabels: ParsedIssueLabel[],
): LinearIssueUpdatePayload {
  const currentLabelIds = issueLabels.map((label) => label.id);
  const updatePayload: LinearIssueUpdatePayload = {};

  if (form.title !== form.issueData.title) updatePayload.title = form.title;
  if (form.description !== (form.issueData.description || "")) {
    updatePayload.description = form.description;
  }
  if (form.stateId !== form.issueData.state_id && form.stateId) {
    updatePayload.state_id = form.stateId;
  }
  if (form.assigneeId !== form.issueData.assignee_id) {
    updatePayload.assignee_id = form.assigneeId || null;
  }
  if (form.priority !== form.issueData.priority) {
    updatePayload.priority = form.priority;
  }
  if (JSON.stringify(form.selectedLabelIds) !== JSON.stringify(currentLabelIds)) {
    updatePayload.label_ids = form.selectedLabelIds;
  }

  return updatePayload;
}

interface IssueDetailContentProps {
  ids: {
    title: string;
    state: string;
    assignee: string;
    priority: string;
    description: string;
  };
  form: IssueDetailFormState;
  issueLabels: ParsedIssueLabel[];
  isMobile: boolean;
  onClose: () => void;
  onFieldChange: (patch: Partial<IssueDetailFormState>) => void;
  onSave: () => void;
  onToggleLabel: (labelId: string) => void;
}

function IssueDetailContent({
  ids,
  form,
  issueLabels,
  isMobile,
  onClose,
  onFieldChange,
  onSave,
  onToggleLabel,
}: IssueDetailContentProps) {
  return (
    <div
      className={
        isMobile
          ? "flex h-full w-full flex-col overflow-y-auto bg-background"
          : "w-[480px] overflow-y-auto border-l bg-background shadow-xl"
      }
      data-testid="issue-detail-content"
    >
      <IssueDetailHeader
        issue={form.issueData}
        isMobile={isMobile}
        onClose={onClose}
      />
      <div className="space-y-4 p-4">
        <input
          id={ids.title}
          type="text"
          aria-label="Issue title"
          value={form.title}
          onChange={(event) => onFieldChange({ title: event.target.value })}
          className="w-full border-none bg-transparent text-lg font-semibold focus:outline-none focus:ring-0"
        />
        <IssueMetaFields ids={ids} form={form} onFieldChange={onFieldChange} />
        <IssueLabelsField
          labels={form.labels}
          issueLabels={issueLabels}
          selectedLabelIds={form.selectedLabelIds}
          onToggleLabel={onToggleLabel}
        />
        <label
          htmlFor={ids.description}
          className="block text-sm font-medium"
        >
          Description
        </label>
        <textarea
          id={ids.description}
          aria-label="Issue description"
          value={form.description}
          onChange={(event) => onFieldChange({ description: event.target.value })}
          rows={8}
          className="w-full rounded-md border px-3 py-2 text-sm"
        />
        <IssueActions form={form} onSave={onSave} />
      </div>
    </div>
  );
}

function IssueDetailHeader({
  issue,
  isMobile,
  onClose,
}: {
  issue: LinearIssue;
  isMobile: boolean;
  onClose: () => void;
}) {
  return (
    <div className="sticky top-0 z-10 flex items-center justify-between border-b bg-background px-4 py-3">
      <div className="flex min-w-0 items-center gap-2">
        {isMobile && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Back"
            data-testid="issue-detail-back"
            className="-ml-2 flex size-11 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <ArrowLeft className="size-5" />
          </button>
        )}
        <span className="truncate text-sm text-muted-foreground">
          {issue.identifier}
        </span>
      </div>
      <div className="flex items-center gap-2">
        {issue.url && (
          <a
            href={issue.url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Open in Linear"
            className="flex size-11 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <ExternalLink className="size-4" />
          </a>
        )}
        {!isMobile && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="flex size-9 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <X className="size-4" />
          </button>
        )}
      </div>
    </div>
  );
}

function IssueMetaFields({
  ids,
  form,
  onFieldChange,
}: {
  ids: IssueDetailContentProps["ids"];
  form: IssueDetailFormState;
  onFieldChange: (patch: Partial<IssueDetailFormState>) => void;
}) {
  const disabled = form.saving || form.loadingMetadata;

  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <IssueSelect
        id={ids.state}
        label="Status"
        value={form.stateId}
        onChange={(value) => onFieldChange({ stateId: value })}
        disabled={disabled}
      >
        <option value="">Select a status</option>
        {form.states.map((state) => (
          <option key={state.id} value={state.id}>
            {state.name}
          </option>
        ))}
      </IssueSelect>
      <IssueSelect
        id={ids.assignee}
        label="Assignee"
        value={form.assigneeId}
        onChange={(value) => onFieldChange({ assigneeId: value })}
        disabled={disabled}
      >
        <option value="">Unassigned</option>
        {form.users.map((user) => (
          <option key={user.id} value={user.id}>
            {user.display_name || user.name}
          </option>
        ))}
      </IssueSelect>
      <div className="space-y-2">
        <IssueSelect
          id={ids.priority}
          label="Priority"
          value={String(form.priority)}
          onChange={(value) => onFieldChange({ priority: Number(value) })}
          disabled={disabled}
        >
          {PRIORITY_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </IssueSelect>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <IssuePriorityIcon priority={form.priority} />
          Current priority
        </div>
      </div>
      <div className="space-y-2">
        <div className="block text-sm font-medium">Updated</div>
        <div className="rounded-md border px-3 py-2 text-sm text-muted-foreground">
          {form.issueData.updated_at
            ? new Date(form.issueData.updated_at).toLocaleString()
            : "Unknown"}
        </div>
      </div>
    </div>
  );
}

function IssueSelect({
  id,
  label,
  value,
  onChange,
  disabled,
  children,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-2">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
        disabled={disabled}
      >
        {children}
      </select>
    </div>
  );
}

function IssueLabelsField({
  labels,
  issueLabels,
  selectedLabelIds,
  onToggleLabel,
}: {
  labels: LinearLabel[];
  issueLabels: ParsedIssueLabel[];
  selectedLabelIds: string[];
  onToggleLabel: (labelId: string) => void;
}) {
  if (labels.length > 0) {
    return (
      <div className="space-y-2">
        <div className="block text-sm font-medium">Labels</div>
        <div className="flex flex-wrap gap-2">
          {labels.map((label) => {
            const selected = selectedLabelIds.includes(label.id);
            return (
              <button
                key={label.id}
                type="button"
                onClick={() => onToggleLabel(label.id)}
                className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                  selected ? "border-primary bg-primary/10" : "border-border"
                }`}
                style={{
                  borderColor: selected ? label.color || undefined : undefined,
                  color: label.color || undefined,
                }}
              >
                {label.name}
              </button>
            );
          })}
        </div>
      </div>
    );
  }

  if (issueLabels.length > 0) {
    return (
      <div className="space-y-2">
        <div className="block text-sm font-medium">Labels</div>
        <div className="flex flex-wrap gap-1.5">
          {issueLabels.map((label) => (
            <span
              key={label.id}
              className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
              style={{
                backgroundColor: label.color ? `${label.color}20` : undefined,
                color: label.color || undefined,
              }}
            >
              {label.name}
            </span>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="block text-sm font-medium">Labels</div>
      <p className="text-sm text-muted-foreground">No labels on this issue.</p>
    </div>
  );
}

function IssueActions({
  form,
  onSave,
}: {
  form: IssueDetailFormState;
  onSave: () => void;
}) {
  return (
    <div className="space-y-2">
      <div className="flex gap-2">
        <Button onClick={onSave} disabled={form.saving} size="sm">
          {form.saving ? "Saving..." : "Save Changes"}
        </Button>
        {form.issueData.url && (
          <Button variant="outline" size="sm" asChild>
            <a href={form.issueData.url} target="_blank" rel="noopener noreferrer">
              Open in Linear
            </a>
          </Button>
        )}
      </div>
      {form.saveError && (
        <p className="text-sm text-destructive">{form.saveError}</p>
      )}
    </div>
  );
}
