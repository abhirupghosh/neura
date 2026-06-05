"use client";

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useReducer,
  useState,
} from "react";
import { Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  createLinearIssue,
  getLinearLabels,
  getLinearUsers,
  getLinearWorkflowStates,
  getProject,
} from "@/lib/api";
import type {
  LinearIssue,
  LinearLabel,
  LinearUser,
  LinearWorkflowState,
  Project,
} from "@/lib/types";

const PRIORITY_OPTIONS = [
  { value: 0, label: "No priority" },
  { value: 1, label: "Urgent" },
  { value: 2, label: "High" },
  { value: 3, label: "Medium" },
  { value: 4, label: "Low" },
];

interface CreateIssueDialogProps {
  projectId: string;
  onCreated?: (issue: LinearIssue) => void;
  triggerLabel?: string;
}

interface IssueFormState {
  project: Project | null;
  states: LinearWorkflowState[];
  users: LinearUser[];
  labels: LinearLabel[];
  title: string;
  description: string;
  stateId: string;
  assigneeId: string;
  priority: number;
  selectedLabelIds: string[];
  loading: boolean;
  metadataLoading: boolean;
  error: string;
}

const INITIAL_ISSUE_FORM_STATE: IssueFormState = {
  project: null,
  states: [],
  users: [],
  labels: [],
  title: "",
  description: "",
  stateId: "",
  assigneeId: "",
  priority: 0,
  selectedLabelIds: [],
  loading: false,
  metadataLoading: false,
  error: "",
};

type IssueFormAction =
  | { type: "patch"; patch: Partial<IssueFormState> }
  | { type: "reset" }
  | { type: "metadata-loading" };

function issueFormReducer(
  state: IssueFormState,
  action: IssueFormAction,
): IssueFormState {
  switch (action.type) {
    case "patch":
      return { ...state, ...action.patch };
    case "metadata-loading":
      return {
        ...state,
        project: null,
        states: [],
        users: [],
        labels: [],
        metadataLoading: true,
        error: "",
      };
    case "reset":
      return INITIAL_ISSUE_FORM_STATE;
  }
}

interface IssueFormBodyProps {
  fieldId: (field: string) => string;
  title: string;
  description: string;
  stateId: string;
  defaultStateId: string;
  assigneeId: string;
  priority: number;
  states: LinearWorkflowState[];
  users: LinearUser[];
  labels: LinearLabel[];
  selectedLabelIds: string[];
  loading: boolean;
  patchForm: (patch: Partial<IssueFormState>) => void;
  toggleLabel: (labelId: string) => void;
}

function IssueFormBody({
  fieldId,
  title,
  description,
  stateId,
  defaultStateId,
  assigneeId,
  priority,
  states,
  users,
  labels,
  selectedLabelIds,
  loading,
  patchForm,
  toggleLabel,
}: IssueFormBodyProps) {
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <label htmlFor={fieldId("title")} className="text-sm font-medium">
          Title
        </label>
        <Input
          id={fieldId("title")}
          value={title}
          onChange={(e) => patchForm({ title: e.target.value })}
          placeholder="Short issue title"
          disabled={loading}
        />
      </div>

      <div className="space-y-2">
        <label
          htmlFor={fieldId("description")}
          className="text-sm font-medium"
        >
          Description
        </label>
        <Textarea
          id={fieldId("description")}
          value={description}
          onChange={(e) => patchForm({ description: e.target.value })}
          placeholder="Describe the issue"
          rows={5}
          disabled={loading}
        />
      </div>

      <div className="grid gap-4 md:grid-cols-3">
        <div className="space-y-2">
          <label
            htmlFor={fieldId("state-id")}
            className="text-sm font-medium"
          >
            Status
          </label>
          <select
            id={fieldId("state-id")}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
            value={stateId || defaultStateId}
            onChange={(e) => patchForm({ stateId: e.target.value })}
            disabled={loading}
          >
            <option value="">Select a status</option>
            {states.map((state) => (
              <option key={state.id} value={state.id}>
                {state.name}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-2">
          <label
            htmlFor={fieldId("assignee-id")}
            className="text-sm font-medium"
          >
            Assignee
          </label>
          <select
            id={fieldId("assignee-id")}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
            value={assigneeId}
            onChange={(e) => patchForm({ assigneeId: e.target.value })}
            disabled={loading}
          >
            <option value="">Unassigned</option>
            {users.map((user) => (
              <option key={user.id} value={user.id}>
                {user.display_name || user.name}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-2">
          <label
            htmlFor={fieldId("priority")}
            className="text-sm font-medium"
          >
            Priority
          </label>
          <select
            id={fieldId("priority")}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
            value={priority}
            onChange={(e) =>
              patchForm({ priority: Number(e.target.value) })
            }
            disabled={loading}
          >
            {PRIORITY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Labels</legend>
        {labels.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No labels available for this Linear team.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {labels.map((label) => {
              const selected = selectedLabelIds.includes(label.id);
              return (
                <button
                  key={label.id}
                  type="button"
                  onClick={() => toggleLabel(label.id)}
                  className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                    selected
                      ? "border-primary bg-primary/10"
                      : "border-border"
                  }`}
                  style={{
                    borderColor: selected
                      ? label.color || undefined
                      : undefined,
                    color: label.color || undefined,
                  }}
                >
                  {label.name}
                </button>
              );
            })}
          </div>
        )}
      </fieldset>
    </div>
  );
}

interface IssueDialogFooterProps {
  loading: boolean;
  canSubmit: boolean;
  onCancel: () => void;
  onSubmit: () => void;
}

function IssueDialogFooter({
  loading,
  canSubmit,
  onCancel,
  onSubmit,
}: IssueDialogFooterProps) {
  return (
    <DialogFooter>
      <Button variant="outline" onClick={onCancel} disabled={loading}>
        Cancel
      </Button>
      <Button onClick={onSubmit} disabled={loading || !canSubmit}>
        {loading ? "Creating…" : "Create issue"}
      </Button>
    </DialogFooter>
  );
}

export function CreateIssueDialog({
  projectId,
  onCreated,
  triggerLabel = "New issue",
}: CreateIssueDialogProps) {
  const idPrefix = useId();
  const [open, setOpen] = useState(false);
  const [form, dispatchForm] = useReducer(
    issueFormReducer,
    INITIAL_ISSUE_FORM_STATE,
  );
  const {
    project,
    states,
    users,
    labels,
    title,
    description,
    stateId,
    assigneeId,
    priority,
    selectedLabelIds,
    loading,
    metadataLoading,
    error,
  } = form;
  const patchForm = useCallback(
    (patch: Partial<IssueFormState>) =>
      dispatchForm({ type: "patch", patch }),
    [],
  );
  const fieldId = (field: string) => `${idPrefix}-${field}`;

  useEffect(() => {
    if (!open) return;

    let cancelled = false;
    dispatchForm({ type: "metadata-loading" });
    getProject(projectId)
      .then(async (currentProject) => {
        if (!currentProject.linear_team_id) {
          if (!cancelled) {
            patchForm({ project: currentProject, metadataLoading: false });
          }
          return;
        }

        const [workflowStates, assignableUsers, issueLabels] =
          await Promise.all([
            getLinearWorkflowStates(currentProject.linear_team_id).catch(
              () => [],
            ),
            getLinearUsers(currentProject.linear_team_id).catch(() => []),
            getLinearLabels(currentProject.linear_team_id).catch(() => []),
          ]);
        if (cancelled) return;
        patchForm({
          project: currentProject,
          states: workflowStates,
          users: assignableUsers,
          labels: issueLabels,
          metadataLoading: false,
        });
      })
      .catch((err) => {
        if (cancelled) return;
        patchForm({
          error:
            err instanceof Error ? err.message : "Failed to load issue metadata",
          metadataLoading: false,
        });
      });
    return () => {
      cancelled = true;
    };
  }, [open, patchForm, projectId]);

  const defaultStateId = useMemo(() => {
    const preferred =
      states.find((state) => state.type === "unstarted") ?? states[0] ?? null;
    return preferred?.id ?? "";
  }, [states]);

  const resetForm = () => {
    dispatchForm({ type: "reset" });
  };

  const toggleLabel = (labelId: string) => {
    patchForm({
      selectedLabelIds: selectedLabelIds.includes(labelId)
        ? selectedLabelIds.filter((id) => id !== labelId)
        : [...selectedLabelIds, labelId],
    });
  };

  const handleSubmit = async () => {
    if (!project?.linear_team_id || !title.trim()) return;

    patchForm({ loading: true, error: "" });
    try {
      const issue = await createLinearIssue({
        title: title.trim(),
        description: description.trim(),
        team_id: project.linear_team_id,
        state_id: stateId || defaultStateId,
        assignee_id: assigneeId || undefined,
        priority,
        project_id: project.linear_project_id || undefined,
        label_ids: selectedLabelIds,
      });
      onCreated?.(issue);
      setOpen(false);
      resetForm();
    } catch (err) {
      patchForm({
        error: err instanceof Error ? err.message : "Failed to create issue",
      });
    } finally {
      patchForm({ loading: false });
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        setOpen(nextOpen);
        if (nextOpen) {
          dispatchForm({ type: "metadata-loading" });
        } else {
          resetForm();
        }
      }}
    >
      <DialogTrigger asChild>
        <Button size="sm">
          <Plus className="mr-2 size-4" />
          {triggerLabel}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-md:!fixed max-md:!inset-0 max-md:!top-0 max-md:!left-0 max-md:!translate-x-0 max-md:!translate-y-0 max-md:!h-[100dvh] max-md:!max-h-[100dvh] max-md:!w-screen max-md:!max-w-none max-md:!rounded-none max-md:!border-0 max-md:overflow-y-auto sm:max-w-2xl"
        data-testid="create-issue-dialog"
      >
        <DialogHeader>
          <DialogTitle>Create issue</DialogTitle>
          <DialogDescription>
            Create a new issue in Neura and sync it to Linear.
          </DialogDescription>
        </DialogHeader>

        {metadataLoading ? (
          <div className="flex items-center gap-2 rounded-md border p-3 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" />
            Loading Linear issue metadata…
          </div>
        ) : project && !project.linear_team_id ? (
          <div className="rounded-md border border-surface-warning-border bg-surface-warning p-3 text-sm text-surface-warning-foreground">
            Bind this Neura project to a Linear team before creating issues.
          </div>
        ) : (
          <IssueFormBody
            fieldId={fieldId}
            title={title}
            description={description}
            stateId={stateId}
            defaultStateId={defaultStateId}
            assigneeId={assigneeId}
            priority={priority}
            states={states}
            users={users}
            labels={labels}
            selectedLabelIds={selectedLabelIds}
            loading={loading}
            patchForm={patchForm}
            toggleLabel={toggleLabel}
          />
        )}

        {error && <p className="text-sm text-destructive">{error}</p>}

        <IssueDialogFooter
          loading={loading}
          canSubmit={!!project?.linear_team_id && !!title.trim()}
          onCancel={() => setOpen(false)}
          onSubmit={handleSubmit}
        />
      </DialogContent>
    </Dialog>
  );
}
