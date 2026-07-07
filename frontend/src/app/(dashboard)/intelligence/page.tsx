"use client";

import { FormEvent, useMemo, useState } from "react";
import useSWR from "swr";
import {
  Activity,
  Bot,
  BrainCircuit,
  CalendarClock,
  ClipboardList,
  Database,
  MessageSquare,
  Network,
  Play,
  type LucideIcon,
  RefreshCcw,
  Send,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { StatusBadge } from "@/components/ui/status-badge";
import type { StatusTone } from "@/components/ui/status-tone";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import {
  controlKnowledgeSchedule,
  isKnowledgeDisabled,
  KnowledgeApiError,
  queryKnowledgeMemory,
  refreshAllKnowledgeSources,
  refreshKnowledgeSource,
  readKnowledgeMemoryCredentials,
  readKnowledgeActivity,
  readKnowledgeBriefs,
  readKnowledgeConversations,
  readKnowledgeReasoning,
  readKnowledgeReview,
  readKnowledgeSchedules,
  readKnowledgeStore,
  readKnowledgeSources,
  readKnowledgeStatus,
  revokeKnowledgeMemoryCredentials,
  type ActivityItemResponse,
  type AutomationControlAction,
  type AutomationControlResponse,
  type CapabilityStatus,
  type KnowledgeBriefsResponse,
  type ConversationActivityItemResponse,
  type DataSurfaceResponse,
  type KnowledgeConversationsResponse,
  type KnowledgeReasoningResponse,
  type KnowledgeReviewQueueResponse,
  type KnowledgeScheduleReconciliationResponse,
  type KnowledgeStoreResponse,
  type KnowledgeSourcesResponse,
  type KnowledgeStatusResponse,
  type MemoryCredentialStatusResponse,
  type MemoryQueryResponse,
  type SourceRefreshResponse,
  type ScheduleOwnershipItemResponse,
  type SourceHealthResponse,
} from "@/lib/knowledge";

type MemoryState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; result: MemoryQueryResponse }
  | { status: "error"; message: string };

type SourceRefreshState =
  | { status: "loading" }
  | { status: "ready"; result: SourceRefreshResponse }
  | { status: "error"; message: string };

type SourceRefreshAllState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; results: SourceRefreshResponse[] }
  | { status: "error"; message: string };

type AutomationControlState =
  | { status: "loading"; action: AutomationControlAction }
  | { status: "ready"; result: AutomationControlResponse }
  | { status: "error"; message: string };

type MemoryCredentialControlState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; result: MemoryCredentialStatusResponse }
  | { status: "error"; message: string };

const UNAVAILABLE_METADATA_LABELS: Record<string, string> = {
  automation_registry: "Schedule control metadata",
  automation_runs: "Automation activity",
  control_events: "Control activity",
  review_items: "Review items",
  source_events: "Source activity",
  knowledge_entities: "Knowledge entities",
  conversation_memory: "Conversation memory",
  reasoning_activity: "Reasoning activity",
  brief_deliveries: "Brief deliveries",
  brief_runs: "Brief runs",
};
const SOURCE_REFRESH_KEYS = new Set([
  "github",
  "linear",
  "notion",
  "slack",
  "calendar",
  "circleback",
  "briefs",
  "knowledge",
  "operations",
]);

export default function IntelligencePage() {
  const [question, setQuestion] = useState("");
  const [memoryState, setMemoryState] = useState<MemoryState>({
    status: "idle",
  });
  const [sourceRefreshState, setSourceRefreshState] = useState<
    Record<string, SourceRefreshState | undefined>
  >({});
  const [sourceRefreshAllState, setSourceRefreshAllState] =
    useState<SourceRefreshAllState>({ status: "idle" });
  const [automationControlState, setAutomationControlState] = useState<
    Record<string, AutomationControlState | undefined>
  >({});
  const [memoryCredentialControlState, setMemoryCredentialControlState] =
    useState<MemoryCredentialControlState>({ status: "idle" });
  const statusQuery = useSWR("knowledge-status", readKnowledgeStatus);
  const sourcesQuery = useSWR("knowledge-sources", readKnowledgeSources);
  const storeQuery = useSWR("knowledge-store", readKnowledgeStore);
  const activityQuery = useSWR("knowledge-activity", () =>
    readKnowledgeActivity(8),
  );
  const conversationsQuery = useSWR("knowledge-conversations", () =>
    readKnowledgeConversations(8),
  );
  const reasoningQuery = useSWR("knowledge-reasoning", () =>
    readKnowledgeReasoning(8),
  );
  const briefsQuery = useSWR("knowledge-briefs", () => readKnowledgeBriefs(8));
  const reviewQuery = useSWR("knowledge-review", readKnowledgeReview);

  const disabled =
    isKnowledgeDisabled(statusQuery.error) &&
    isKnowledgeDisabled(sourcesQuery.error) &&
    isKnowledgeDisabled(storeQuery.error) &&
    isKnowledgeDisabled(activityQuery.error) &&
    isKnowledgeDisabled(conversationsQuery.error) &&
    isKnowledgeDisabled(reasoningQuery.error) &&
    isKnowledgeDisabled(briefsQuery.error) &&
    isKnowledgeDisabled(reviewQuery.error);
  const memoryAnswerStatus = memoryCapabilityStatus(statusQuery.data);
  const memoryAnswerDetail = memoryCapabilityDetail(statusQuery.data);
  const canAskMemory =
    statusQuery.data?.flags.memory_query === true && memoryAnswerStatus === "ready";
  const canRefreshSources =
    statusQuery.data?.flags.automations === true &&
    statusQuery.data?.flags.source_refresh === true;
  const canControlAutomations =
    statusQuery.data?.flags.automations === true &&
    statusQuery.data?.flags.automation_control === true;
  const canLoadSchedules = statusQuery.data?.flags.schedule_reconciliation === true;
  const canLoadMemoryCredentials =
    statusQuery.data?.flags.memory_credentials === true;
  const schedulesQuery = useSWR(
    canLoadSchedules ? "knowledge-schedules" : null,
    readKnowledgeSchedules,
  );
  const memoryCredentialsQuery = useSWR(
    canLoadMemoryCredentials ? "knowledge-memory-credentials" : null,
    readKnowledgeMemoryCredentials,
  );

  async function handleAsk(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || memoryState.status === "loading" || !canAskMemory) return;
    setMemoryState({ status: "loading" });
    try {
      const result = await queryKnowledgeMemory({
        question: trimmed,
        scope: "user",
        limit: 5,
      });
      setMemoryState({ status: "ready", result });
    } catch (error) {
      setMemoryState({
        status: "error",
        message: errorMessage(error),
      });
    }
  }

  async function handleSourceRefresh(sourceKey: string) {
    if (!isSourceRefreshKey(sourceKey)) return;
    setSourceRefreshState((current) => ({
      ...current,
      [sourceKey]: { status: "loading" },
    }));
    try {
      const result = await refreshKnowledgeSource(sourceKey);
      setSourceRefreshState((current) => ({
        ...current,
        [sourceKey]: { status: "ready", result },
      }));
    } catch (error) {
      setSourceRefreshState((current) => ({
        ...current,
        [sourceKey]: { status: "error", message: sourceRefreshErrorMessage(error) },
      }));
    }
  }

  async function handleAllSourceRefresh() {
    if (!canRefreshSources || sourceRefreshAllState.status === "loading") return;
    setSourceRefreshAllState({ status: "loading" });
    try {
      const response = await refreshAllKnowledgeSources();
      setSourceRefreshState((current) => {
        const next = { ...current };
        for (const result of response.results) {
          next[result.source_key] = { status: "ready", result };
        }
        return next;
      });
      setSourceRefreshAllState({ status: "ready", results: response.results });
    } catch (error) {
      setSourceRefreshAllState({
        status: "error",
        message: sourceRefreshErrorMessage(error),
      });
    }
  }

  async function handleAutomationControl(
    controlKey: string,
    action: AutomationControlAction,
  ) {
    setAutomationControlState((current) => ({
      ...current,
      [controlKey]: { status: "loading", action },
    }));
    try {
      const result = await controlKnowledgeSchedule(controlKey, action);
      setAutomationControlState((current) => ({
        ...current,
        [controlKey]: { status: "ready", result },
      }));
    } catch (error) {
      setAutomationControlState((current) => ({
        ...current,
        [controlKey]: {
          status: "error",
          message: automationControlErrorMessage(error),
        },
      }));
    }
  }

  async function handleMemoryCredentialRevoke() {
    if (
      !canLoadMemoryCredentials ||
      memoryCredentialControlState.status === "loading"
    ) {
      return;
    }
    setMemoryCredentialControlState({ status: "loading" });
    try {
      const result = await revokeKnowledgeMemoryCredentials();
      setMemoryCredentialControlState({ status: "ready", result });
      if (typeof memoryCredentialsQuery.mutate === "function") {
        void memoryCredentialsQuery.mutate(result, { revalidate: false });
      }
    } catch (error) {
      setMemoryCredentialControlState({
        status: "error",
        message: memoryCredentialControlErrorMessage(error),
      });
    }
  }

  if (disabled) {
    return (
      <EmptyState
        icon={BrainCircuit}
        title="Intelligence is not enabled"
        description="Neura intelligence surfaces are currently unavailable."
      />
    );
  }

  return (
    <div className="space-y-5">
      <PageHeader />
      <StatusSummary
        status={statusQuery.data}
        sources={sourcesQuery.data}
        isLoading={statusQuery.isLoading || sourcesQuery.isLoading}
        error={statusQuery.error}
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(340px,0.8fr)]">
        <SourceHealthPanel
          sources={sourcesQuery.data}
          isLoading={sourcesQuery.isLoading}
          error={sourcesQuery.error}
          canRefreshSources={canRefreshSources}
          refreshState={sourceRefreshState}
          allRefreshState={sourceRefreshAllState}
          onRefresh={handleSourceRefresh}
          onRefreshAll={handleAllSourceRefresh}
        />
        <div className="space-y-4">
          <MemoryPanel
            question={question}
            memoryState={memoryState}
            canAskMemory={canAskMemory}
            memoryAnswerStatus={memoryAnswerStatus}
            memoryAnswerDetail={memoryAnswerDetail}
            memoryAnswersEnabled={statusQuery.data?.flags.memory_query === true}
            onQuestionChange={setQuestion}
            onSubmit={handleAsk}
          />
          {canLoadMemoryCredentials ? (
            <MemoryAccessPanel
              enabled={canLoadMemoryCredentials}
              status={memoryCredentialsQuery.data}
              isLoading={memoryCredentialsQuery.isLoading}
              error={memoryCredentialsQuery.error}
              controlState={memoryCredentialControlState}
              onRevoke={handleMemoryCredentialRevoke}
            />
          ) : null}
        </div>
      </div>
      <KnowledgeStorePanel
        store={storeQuery.data}
        isLoading={storeQuery.isLoading}
        error={storeQuery.error}
      />
      <ActivityPanel
        items={activityQuery.data?.items}
        unavailable={activityQuery.data?.unavailable ?? []}
        isLoading={activityQuery.isLoading}
        error={activityQuery.error}
      />
      <ConversationActivityPanel
        conversations={conversationsQuery.data}
        isLoading={conversationsQuery.isLoading}
        error={conversationsQuery.error}
      />
      <ReasoningActivityPanel
        reasoning={reasoningQuery.data}
        isLoading={reasoningQuery.isLoading}
        error={reasoningQuery.error}
      />
      <BriefActivityPanel
        briefs={briefsQuery.data}
        isLoading={briefsQuery.isLoading}
        error={briefsQuery.error}
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(360px,0.75fr)]">
        <DataMapPanel
          surfaces={statusQuery.data?.data_surfaces ?? []}
          status={statusQuery.data}
          memoryAccess={
            memoryCredentialControlState.status === "ready"
              ? memoryCredentialControlState.result
              : memoryCredentialsQuery.data
          }
          memoryAccessError={memoryCredentialsQuery.error}
          memoryAccessLoading={memoryCredentialsQuery.isLoading}
          isLoading={statusQuery.isLoading}
          error={statusQuery.error}
        />
        <ReviewQueuePanel
          review={reviewQuery.data}
          isLoading={reviewQuery.isLoading}
          error={reviewQuery.error}
        />
      </div>
      <ScheduleOwnershipPanel
        enabled={canLoadSchedules}
        schedules={schedulesQuery.data}
        isLoading={schedulesQuery.isLoading}
        error={schedulesQuery.error}
        canControlAutomations={canControlAutomations}
        controlState={automationControlState}
        onControl={handleAutomationControl}
      />
    </div>
  );
}

function PageHeader() {
  return (
    <div className="flex flex-col gap-2 md:flex-row md:items-end md:justify-between">
      <div>
        <h1 className="text-2xl font-bold">Intelligence</h1>
        <p className="text-sm text-muted-foreground">
          Knowledge sources, memory, and scheduled work.
        </p>
      </div>
      <Badge variant="outline" className="w-fit">
        Neura
      </Badge>
    </div>
  );
}

function StatusSummary({
  status,
  sources,
  isLoading,
  error,
}: {
  status?: KnowledgeStatusResponse;
  sources?: KnowledgeSourcesResponse;
  isLoading: boolean;
  error: unknown;
}) {
  const metrics = useMemo(() => {
    const capabilities = status?.capabilities ?? [];
    const ready = capabilities.filter((item) => item.status === "ready").length;
    const available = capabilities.filter(
      (item) => item.status === "ready" || item.status === "available",
    ).length;
    const activeSources =
      sources?.sources.filter((source) => source.freshness_status === "active")
        .length ?? 0;
    return [
      {
        label: "Capabilities",
        value: capabilities.length ? `${available}/${capabilities.length}` : "-",
        detail: ready ? `${ready} ready` : "No ready capability visible",
        icon: BrainCircuit,
      },
      {
        label: "Sources",
        value: sources ? `${activeSources}/${sources.sources.length}` : "-",
        detail: sources
          ? `${sources.activity_window_days} day activity window`
          : "No source status visible",
        icon: Database,
      },
      {
        label: "Automations",
        value: String(status?.managed_automations.length ?? "-"),
        detail: status?.flags.automations ? "Enabled" : "Disabled",
        icon: Bot,
      },
      {
        label: "Memory Answers",
        value: flagValue(status?.flags.memory_query),
        detail: status?.flags.memory_query ? "Enabled" : "Disabled",
        icon: Activity,
      },
    ];
  }, [sources, status]);

  return (
    <section className="rounded-md border bg-card" data-testid="intelligence-summary">
      <div className="grid gap-px overflow-hidden rounded-md bg-border sm:grid-cols-2 xl:grid-cols-4">
        {metrics.map((metric) => (
          <div key={metric.label} className="bg-card p-4">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="text-xs font-medium text-muted-foreground">
                  {metric.label}
                </p>
                <p className="mt-1 text-2xl font-semibold leading-none">
                  {isLoading ? "..." : metric.value}
                </p>
              </div>
              <metric.icon className="size-5 shrink-0 text-muted-foreground" />
            </div>
            <p className="mt-2 truncate text-xs text-muted-foreground">
              {error ? errorMessage(error) : metric.detail}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

function SourceHealthPanel({
  sources,
  isLoading,
  error,
  canRefreshSources,
  refreshState,
  allRefreshState,
  onRefresh,
  onRefreshAll,
}: {
  sources?: KnowledgeSourcesResponse;
  isLoading: boolean;
  error: unknown;
  canRefreshSources: boolean;
  refreshState: Record<string, SourceRefreshState | undefined>;
  allRefreshState: SourceRefreshAllState;
  onRefresh: (sourceKey: string) => void;
  onRefreshAll: () => void;
}) {
  const hasRefreshableSources =
    sources?.sources.some((source) => isSourceRefreshKey(source.key)) ?? false;
  const canRefreshAll = canRefreshSources && hasRefreshableSources;
  const allRefreshLabel = isLoading
    ? "Loading source controls..."
    : sourceRefreshAllControlLabel(
        canRefreshSources,
        hasRefreshableSources,
        allRefreshState,
      );
  return (
    <section className="rounded-md border bg-card" data-testid="source-health-panel">
      <PanelHeader
        icon={Database}
        title="Sources"
        detail={
          sources
            ? `Last ${sources.activity_window_days} days`
            : "Current source status"
        }
      />
      <div className="flex flex-col gap-3 border-b px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="text-xs text-muted-foreground">
          {allRefreshLabel}
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="w-full sm:w-auto"
          disabled={!canRefreshAll || allRefreshState.status === "loading"}
          onClick={onRefreshAll}
        >
          <RefreshCcw
            className={`mr-2 size-4 ${
              allRefreshState.status === "loading" ? "animate-spin" : ""
            }`}
          />
          Refresh all
        </Button>
      </div>
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : sources ? (
        <SourceHealthTable
          sources={sources.sources}
          canRefreshSources={canRefreshSources}
          refreshState={refreshState}
          onRefresh={onRefresh}
        />
      ) : null}
      {unavailableMetadataMessage(sources?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(sources?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function SourceHealthTable({
  sources,
  canRefreshSources,
  refreshState,
  onRefresh,
}: {
  sources: SourceHealthResponse[];
  canRefreshSources: boolean;
  refreshState: Record<string, SourceRefreshState | undefined>;
  onRefresh: (sourceKey: string) => void;
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Source</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Events</TableHead>
          <TableHead>Last Activity</TableHead>
          <TableHead>Schedules</TableHead>
          <TableHead>Control</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {sources.map((source) => (
          <TableRow key={source.key}>
            <TableCell className="whitespace-normal">
              <div className="font-medium">{source.label}</div>
              <div className="text-xs text-muted-foreground">
                {source.scope}
              </div>
            </TableCell>
            <TableCell>
              <StatusBadge status={source.freshness_status} dot />
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              <div>{source.total_events} total</div>
              <div className="text-xs text-muted-foreground">
                {source.processed_events} processed, {source.open_events} open,{" "}
                {source.failed_events} failed
              </div>
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {formatDateTime(source.last_event_at)}
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {source.managed_automation_count ? (
                <div className="flex flex-wrap gap-1">
                  {source.managed_automation_names.slice(0, 3).map((name) => (
                    <Badge key={name} variant="secondary">
                      {name}
                    </Badge>
                  ))}
                  {source.managed_automation_names.length > 3 ? (
                    <Badge variant="outline">
                      +{source.managed_automation_names.length - 3}
                    </Badge>
                  ) : null}
                </div>
              ) : (
                <span className="text-muted-foreground">None visible</span>
              )}
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              <SourceRefreshControl
                source={source}
                enabled={canRefreshSources}
                state={refreshState[source.key]}
                onRefresh={onRefresh}
              />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function SourceRefreshControl({
  source,
  enabled,
  state,
  onRefresh,
}: {
  source: SourceHealthResponse;
  enabled: boolean;
  state?: SourceRefreshState;
  onRefresh: (sourceKey: string) => void;
}) {
  const canRefresh = enabled && isSourceRefreshKey(source.key);
  return (
    <div className="space-y-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={!canRefresh || state?.status === "loading"}
        onClick={() => onRefresh(source.key)}
      >
        <RefreshCcw
          className={`mr-2 size-4 ${state?.status === "loading" ? "animate-spin" : ""}`}
        />
        Refresh
      </Button>
      <div className="text-xs text-muted-foreground">
        {sourceRefreshControlLabel(source.key, enabled, state)}
      </div>
    </div>
  );
}

function KnowledgeStorePanel({
  store,
  isLoading,
  error,
}: {
  store?: KnowledgeStoreResponse;
  isLoading: boolean;
  error: unknown;
}) {
  const metrics = [
    { label: "Entities", value: store?.total_entities ?? 0 },
    { label: "Relationships", value: store?.total_relationships ?? 0 },
    { label: "Facts", value: store?.total_facts ?? 0 },
    { label: "Needs refresh", value: store?.dirty_entities ?? 0 },
  ];
  return (
    <section className="rounded-md border bg-card" data-testid="knowledge-store-panel">
      <PanelHeader
        icon={Network}
        title="Knowledge Store"
        detail={
          store?.latest_entity_at
            ? `Updated ${formatDateTime(store.latest_entity_at)}`
            : "Inventory"
        }
      />
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : store ? (
        <div>
          <div className="grid gap-px border-b bg-border sm:grid-cols-2 xl:grid-cols-4">
            {metrics.map((metric) => (
              <div key={metric.label} className="bg-card px-4 py-3">
                <div className="text-xs text-muted-foreground">{metric.label}</div>
                <div className="mt-1 text-xl font-semibold">{metric.value}</div>
              </div>
            ))}
          </div>
          <KnowledgeStoreTable title="Entity inventory" items={store.entity_types} />
          <KnowledgeStoreTable title="Source inventory" items={store.sources} />
        </div>
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No knowledge inventory is visible.
        </div>
      )}
      {unavailableMetadataMessage(store?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(store?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function KnowledgeStoreTable({
  title,
  items,
}: {
  title: string;
  items: KnowledgeStoreResponse["entity_types"];
}) {
  if (!items.length) return null;
  return (
    <div className="border-b last:border-b-0">
      <div className="px-4 py-3 text-sm font-medium">{title}</div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Bucket</TableHead>
            <TableHead>Entities</TableHead>
            <TableHead>Needs refresh</TableHead>
            <TableHead>Latest</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((item) => (
            <TableRow key={`${item.kind}-${item.key}`}>
              <TableCell className="whitespace-normal">
                <div className="font-medium">{item.label}</div>
                <div className="text-xs text-muted-foreground">{item.scope}</div>
              </TableCell>
              <TableCell className="whitespace-normal text-sm">
                {item.total_entities}
              </TableCell>
              <TableCell className="whitespace-normal text-sm">
                {item.dirty_entities}
              </TableCell>
              <TableCell className="whitespace-normal text-sm">
                {formatDateTime(item.latest_entity_at)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function MemoryPanel({
  question,
  memoryState,
  canAskMemory,
  memoryAnswerStatus,
  memoryAnswerDetail,
  memoryAnswersEnabled,
  onQuestionChange,
  onSubmit,
}: {
  question: string;
  memoryState: MemoryState;
  canAskMemory: boolean;
  memoryAnswerStatus?: CapabilityStatus;
  memoryAnswerDetail?: string;
  memoryAnswersEnabled: boolean;
  onQuestionChange: (value: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}) {
  return (
    <section className="rounded-md border bg-card" data-testid="memory-panel">
      <PanelHeader icon={BrainCircuit} title="Memory" detail="Personal scope" />
      <form className="space-y-3 p-4" onSubmit={onSubmit}>
        <Textarea
          value={question}
          onChange={(event) => onQuestionChange(event.target.value)}
          placeholder="Ask a memory question"
          rows={4}
        />
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs text-muted-foreground">
            {memoryReadinessLabel({
              canAskMemory,
              enabled: memoryAnswersEnabled,
              status: memoryAnswerStatus,
              detail: memoryAnswerDetail,
            })}
          </p>
          <Button type="submit" size="sm" disabled={!question.trim() || !canAskMemory}>
            {memoryState.status === "loading" ? (
              <RefreshCcw className="mr-2 size-4 animate-spin" />
            ) : (
              <Send className="mr-2 size-4" />
            )}
            Ask
          </Button>
        </div>
      </form>
      <MemoryResult state={memoryState} />
    </section>
  );
}

function MemoryResult({ state }: { state: MemoryState }) {
  if (state.status === "idle") return null;
  if (state.status === "loading") {
    return <div className="border-t p-4 text-sm text-muted-foreground">Loading answer...</div>;
  }
  if (state.status === "error") {
    return <PanelError message={state.message} />;
  }
  return (
    <div className="space-y-3 border-t p-4">
      <div className="flex items-center gap-2">
        <StatusBadge status={state.result.status} dot />
        {state.result.latency_ms ? (
          <span className="text-xs text-muted-foreground">
            {state.result.latency_ms} ms
          </span>
        ) : null}
      </div>
      <p className="whitespace-pre-wrap text-sm leading-6">{state.result.answer}</p>
      {state.result.citations.length ? (
        <div className="space-y-1">
          {state.result.citations.slice(0, 4).map((citation) => (
            <div
              key={`${citation.title}-${citation.scope}`}
              className="text-xs text-muted-foreground"
            >
              {citation.title} · {citation.scope}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function MemoryAccessPanel({
  enabled,
  status,
  isLoading,
  error,
  controlState,
  onRevoke,
}: {
  enabled: boolean;
  status?: MemoryCredentialStatusResponse;
  isLoading: boolean;
  error: unknown;
  controlState: MemoryCredentialControlState;
  onRevoke: () => void;
}) {
  const currentStatus =
    controlState.status === "ready" ? controlState.result : status;
  const canRevoke =
    enabled &&
    Boolean(currentStatus?.configured) &&
    !currentStatus?.revoked &&
    controlState.status !== "loading";
  return (
    <section className="rounded-md border bg-card" data-testid="memory-access-panel">
      <PanelHeader icon={BrainCircuit} title="Memory Access" detail="Admin metadata" />
      {!enabled ? (
        <div className="p-4 text-sm text-muted-foreground">
          Memory access controls are currently unavailable.
        </div>
      ) : isLoading ? (
        <LoadingRows rows={3} />
      ) : error ? (
        <PanelError message={memoryCredentialControlErrorMessage(error)} />
      ) : currentStatus ? (
        <div className="space-y-4 p-4">
          <div className="flex items-center justify-between gap-3">
            <StatusBadge
              status={memoryCredentialStatus(currentStatus)}
              tone={memoryCredentialStatusTone(currentStatus)}
              dot
            >
              {memoryCredentialStatusLabel(currentStatus)}
            </StatusBadge>
            <span className="text-xs text-muted-foreground">
              Latest metadata: {memoryCredentialMetadataTime(currentStatus)}
            </span>
          </div>
          <div className="grid gap-px overflow-hidden rounded-md bg-border sm:grid-cols-2">
            <MemoryAccessMetric
              label="Connection fields"
              value={memoryCredentialFieldLabel(currentStatus)}
            />
            <MemoryAccessMetric
              label="Identifier suffix"
              value={memoryCredentialIdentifierLabel(currentStatus.client_id_suffix)}
            />
          </div>
          {(() => {
            const policySummary = memoryPolicySummaryForStatus(currentStatus);
            return policySummary ? <MemoryAccessPolicySummary summary={policySummary} /> : null;
          })()}
          <MemoryAccessPolicyList items={currentStatus.policy_requirements ?? []} />
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-xs text-muted-foreground">
              {memoryCredentialControlLabel(controlState)}
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!canRevoke}
              onClick={onRevoke}
            >
              {controlState.status === "loading" ? (
                <RefreshCcw className="mr-2 size-4 animate-spin" />
              ) : null}
              Revoke
            </Button>
          </div>
        </div>
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No memory access metadata is visible.
        </div>
      )}
    </section>
  );
}

type MemoryPolicySummary = NonNullable<MemoryCredentialStatusResponse["policy_summary"]>;

function MemoryAccessPolicySummary({ summary }: { summary: MemoryPolicySummary }) {
  return (
    <div className="rounded-md border p-3 text-xs text-muted-foreground">
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <span>
          Ready: <span className="font-medium text-foreground">{summary.ready}</span>
        </span>
        <span>
          Needs setup:{" "}
          <span className="font-medium text-foreground">{summary.needs_setup}</span>
        </span>
        <span>
          Needs review:{" "}
          <span className="font-medium text-foreground">{summary.needs_review}</span>
        </span>
      </div>
      <div className="mt-1">
        Next review: {memoryPolicyNextReviewLabel(summary.next_review)}
      </div>
    </div>
  );
}

function memoryPolicySummaryForStatus(
  status: MemoryCredentialStatusResponse,
): MemoryPolicySummary | null {
  if (status.policy_summary) return status.policy_summary;
  const requirements = status.policy_requirements ?? [];
  if (!requirements.length) return null;
  const ready = requirements.filter((item) => item.status === "ready").length;
  const needsSetup = requirements.filter((item) => item.status === "needs_setup").length;
  const needsReview = requirements.filter((item) => item.status === "needs_review").length;
  return {
    total: requirements.length,
    ready,
    needs_setup: needsSetup,
    needs_review: needsReview,
    next_review: memoryPolicyNextReviewForRequirements(requirements),
  };
}

function memoryPolicyNextReviewForRequirements(
  requirements: NonNullable<MemoryCredentialStatusResponse["policy_requirements"]>,
): MemoryPolicySummary["next_review"] {
  const statusByKey = new Map(requirements.map((item) => [item.key, item.status]));
  if (statusByKey.get("credential_provisioning") === "needs_setup") {
    return "credential_setup";
  }
  if (statusByKey.get("audit_trail") === "needs_review") {
    return "audit_review";
  }
  if (statusByKey.get("data_residency") === "needs_review") {
    return "data_residency_review";
  }
  if (requirements.some((item) => item.status === "needs_review")) {
    return "policy_review";
  }
  return "none";
}

function MemoryAccessPolicyList({
  items,
}: {
  items: NonNullable<MemoryCredentialStatusResponse["policy_requirements"]>;
}) {
  const safeItems = items
    .map(memoryAccessPolicyCopy)
    .filter((item): item is { label: string; status: string; detail: string } =>
      Boolean(item),
    );
  if (!safeItems.length) return null;
  return (
    <div className="rounded-md border p-3">
      <div className="text-xs font-medium text-muted-foreground">Policy readiness</div>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        {safeItems.map((item) => (
          <div key={item.label} className="space-y-1">
            <div className="flex items-center gap-2 text-sm">
              <StatusBadge status={item.status} dot />
              <span>{item.label}</span>
            </div>
            <div className="text-xs text-muted-foreground">{item.detail}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function MemoryAccessMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-card p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-sm font-medium">{value}</div>
    </div>
  );
}

function ActivityPanel({
  items,
  unavailable,
  isLoading,
  error,
}: {
  items?: ActivityItemResponse[];
  unavailable: string[];
  isLoading: boolean;
  error: unknown;
}) {
  return (
    <section className="rounded-md border bg-card" data-testid="activity-panel">
      <PanelHeader icon={Activity} title="Activity" detail="Recent metadata" />
      {isLoading ? (
        <LoadingRows rows={5} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : items?.length ? (
        <div className="divide-y">
          {items.map((item) => (
            <div
              key={item.key}
              className="grid gap-3 px-4 py-3 text-sm md:grid-cols-[minmax(0,1fr)_140px_170px]"
            >
              <div className="min-w-0">
                <div className="truncate font-medium">{item.label}</div>
                <div className="truncate text-xs text-muted-foreground">
                  {item.detail}
                </div>
              </div>
              <StatusBadge
                status={item.status}
                tone={activityStatusTone(item)}
                dot
                className="self-start"
              />
              <div className="text-xs text-muted-foreground md:text-right">
                {formatDateTime(item.occurred_at)}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No recent activity is visible.
        </div>
      )}
      {unavailableMetadataMessage(unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function activityStatusTone(item: ActivityItemResponse): StatusTone | undefined {
  if (item.kind === "managed_output" && item.status === "recorded") return "success";
  if (item.kind !== "managed_schedule") return undefined;
  if (item.status === "ok") return "success";
  if (item.status === "warning") return "warning";
  return undefined;
}

function ConversationActivityPanel({
  conversations,
  isLoading,
  error,
}: {
  conversations?: KnowledgeConversationsResponse;
  isLoading: boolean;
  error: unknown;
}) {
  return (
    <section className="rounded-md border bg-card" data-testid="conversation-activity-panel">
      <PanelHeader
        icon={MessageSquare}
        title="Conversations"
        detail={
          conversations ? `${conversations.items.length} items` : "Owner metadata"
        }
      />
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : conversations?.items.length ? (
        <ConversationActivityTable items={conversations.items} />
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No conversation metadata is visible.
        </div>
      )}
      {unavailableMetadataMessage(conversations?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(conversations?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function ConversationActivityTable({
  items,
}: {
  items: ConversationActivityItemResponse[];
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Conversation</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Messages</TableHead>
          <TableHead>Last Activity</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.key}>
            <TableCell className="whitespace-normal">
              <div className="font-medium">{item.label}</div>
              <div className="text-xs text-muted-foreground">
                {conversationKindLabel(item)}
              </div>
            </TableCell>
            <TableCell>
              <StatusBadge status={item.status} dot />
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {item.message_count}
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {formatDateTime(item.last_activity_at)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function ReasoningActivityPanel({
  reasoning,
  isLoading,
  error,
}: {
  reasoning?: KnowledgeReasoningResponse;
  isLoading: boolean;
  error: unknown;
}) {
  return (
    <section className="rounded-md border bg-card" data-testid="reasoning-activity-panel">
      <PanelHeader
        icon={BrainCircuit}
        title="Reasoning"
        detail={reasoning ? `${reasoning.items.length} items` : "Owner metadata"}
      />
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : reasoning?.items.length ? (
        <ReasoningActivityTable items={reasoning.items} />
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No reasoning metadata is visible.
        </div>
      )}
      {unavailableMetadataMessage(reasoning?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(reasoning?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function ReasoningActivityTable({
  items,
}: {
  items: KnowledgeReasoningResponse["items"];
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Reasoning</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Tokens</TableHead>
          <TableHead>Last Activity</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.key}>
            <TableCell className="whitespace-normal">
              <div className="font-medium">{item.label}</div>
              <div className="text-xs text-muted-foreground">
                {item.reasoning_tokens} reasoning tokens
              </div>
            </TableCell>
            <TableCell>
              <StatusBadge status={item.status} dot />
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {item.total_tokens}
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {formatDateTime(item.occurred_at)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function BriefActivityPanel({
  briefs,
  isLoading,
  error,
}: {
  briefs?: KnowledgeBriefsResponse;
  isLoading: boolean;
  error: unknown;
}) {
  return (
    <section className="rounded-md border bg-card" data-testid="brief-activity-panel">
      <PanelHeader
        icon={ClipboardList}
        title="Briefs"
        detail={briefs ? `${briefs.items.length} items` : "Owner metadata"}
      />
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : briefs?.items.length ? (
        <BriefActivityTable items={briefs.items} />
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No brief metadata is visible.
        </div>
      )}
      {unavailableMetadataMessage(briefs?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(briefs?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function BriefActivityTable({
  items,
}: {
  items: KnowledgeBriefsResponse["items"];
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Brief</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Scope</TableHead>
          <TableHead>Last Activity</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.key}>
            <TableCell className="whitespace-normal">
              <div className="font-medium">{item.label}</div>
              <div className="text-xs text-muted-foreground">
                {briefKindLabel(item.kind)}
              </div>
            </TableCell>
            <TableCell>
              <StatusBadge status={item.status} dot />
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {item.scope}
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {formatDateTime(item.occurred_at)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function DataMapPanel({
  surfaces,
  status,
  memoryAccess,
  memoryAccessError,
  memoryAccessLoading,
  isLoading,
  error,
}: {
  surfaces: DataSurfaceResponse[];
  status?: KnowledgeStatusResponse;
  memoryAccess?: MemoryCredentialStatusResponse;
  memoryAccessError: unknown;
  memoryAccessLoading: boolean;
  isLoading: boolean;
  error: unknown;
}) {
  const controlItems = dataControlStatusItems({
    status,
    memoryAccess,
    memoryAccessError,
    memoryAccessLoading,
  });

  return (
    <section className="rounded-md border bg-card" data-testid="data-map-panel">
      <PanelHeader
        icon={Network}
        title="Data Map"
        detail={surfaces.length ? `${surfaces.length} surfaces` : "Storage boundaries"}
      />
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={errorMessage(error)} />
      ) : surfaces.length ? (
        <>
          <div
            className="border-b px-4 py-3"
            data-testid="data-control-status-map"
          >
            <div className="mb-2 text-xs font-medium text-muted-foreground">
              Control Status
            </div>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {controlItems.map((item) => (
                <div
                  key={item.key}
                  className="flex min-w-0 items-center justify-between gap-3 rounded-md bg-muted/40 px-3 py-2"
                  data-testid={`data-control-${item.key}`}
                >
                  <div className="min-w-0">
                    <div className="truncate text-sm font-medium">{item.label}</div>
                    <div className="truncate text-xs text-muted-foreground">
                      {item.detail}
                    </div>
                  </div>
                  <StatusBadge status={item.status} dot />
                </div>
              ))}
            </div>
          </div>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Surface</TableHead>
                <TableHead>Scope</TableHead>
                <TableHead>Records</TableHead>
                <TableHead>Controls</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {surfaces.map((surface) => (
                <TableRow key={surface.key}>
                  <TableCell className="whitespace-normal">
                    <div className="font-medium">{surface.label}</div>
                    <div className="text-xs text-muted-foreground">
                      {compactList(surface.receives)}
                    </div>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={surface.scope} dot />
                  </TableCell>
                  <TableCell className="whitespace-normal text-sm">
                    {compactList(surface.records)}
                  </TableCell>
                  <TableCell className="whitespace-normal text-sm">
                    {compactList(surface.controls)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </>
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No data-map metadata is visible.
        </div>
      )}
    </section>
  );
}

function ReviewQueuePanel({
  review,
  isLoading,
  error,
}: {
  review?: KnowledgeReviewQueueResponse;
  isLoading: boolean;
  error: unknown;
}) {
  return (
    <section className="rounded-md border bg-card" data-testid="review-queue-panel">
      <PanelHeader
        icon={ClipboardList}
        title="Review Queue"
        detail={review ? `${review.open_count} open` : "Owned metadata"}
      />
      {isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={reviewErrorMessage(error)} />
      ) : review ? (
        <div className="space-y-4 p-4">
          <div className="flex items-center justify-between gap-3">
            <StatusBadge status={review.status} dot />
            <span className="text-xs text-muted-foreground">
              Latest metadata: {formatDateTime(review.latest_item_at)}
            </span>
          </div>
          <div className="grid gap-px overflow-hidden rounded-md bg-border sm:grid-cols-3">
            <ReviewMetric label="Open" value={review.open_count} />
            <ReviewMetric label="Overdue" value={review.overdue_count} />
            <ReviewMetric label="Due soon" value={review.due_soon_count} />
          </div>
          <div className="grid gap-2 text-sm sm:grid-cols-2">
            <ReviewBreakdown label="Suggested" value={review.suggested_count} />
            <ReviewBreakdown label="Active" value={review.active_count} />
            <ReviewBreakdown label="Snoozed" value={review.snoozed_count} />
            <ReviewBreakdown label="Other" value={review.other_count} />
          </div>
        </div>
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No review metadata is visible.
        </div>
      )}
      {unavailableMetadataMessage(review?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(review?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function ReviewMetric({ label, value }: { label: string; value: number }) {
  return (
    <div className="bg-card p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-2xl font-semibold leading-none">{value}</div>
    </div>
  );
}

function ReviewBreakdown({ label, value }: { label: string; value: number }) {
  return (
    <div className="flex items-center justify-between gap-3 rounded-md border px-3 py-2">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-medium">{value}</span>
    </div>
  );
}

function ScheduleOwnershipPanel({
  enabled,
  schedules,
  isLoading,
  error,
  canControlAutomations,
  controlState,
  onControl,
}: {
  enabled: boolean;
  schedules?: KnowledgeScheduleReconciliationResponse;
  isLoading: boolean;
  error: unknown;
  canControlAutomations: boolean;
  controlState: Record<string, AutomationControlState | undefined>;
  onControl: (controlKey: string, action: AutomationControlAction) => void;
}) {
  const summary = schedules ? scheduleSummaryForResponse(schedules) : undefined;
  return (
    <section className="rounded-md border bg-card" data-testid="schedule-ownership-panel">
      <PanelHeader
        icon={CalendarClock}
        title="Schedule Ownership"
        detail={schedules ? `${schedules.items.length} schedules` : "Control coverage"}
      />
      {!enabled ? (
        <div className="p-4 text-sm text-muted-foreground">
          Schedule ownership is currently unavailable.
        </div>
      ) : isLoading ? (
        <LoadingRows rows={4} />
      ) : error ? (
        <PanelError message={scheduleErrorMessage(error)} />
      ) : schedules?.items.length && summary ? (
        <>
          <ScheduleReconciliationSummary summary={summary} />
          <ScheduleOwnershipTable
            items={schedules.items}
            canControlAutomations={canControlAutomations}
            controlState={controlState}
            onControl={onControl}
          />
        </>
      ) : (
        <div className="p-4 text-sm text-muted-foreground">
          No schedule ownership metadata is visible.
        </div>
      )}
      {unavailableMetadataMessage(schedules?.unavailable) ? (
        <div className="border-t px-4 py-3 text-xs text-muted-foreground">
          {unavailableMetadataMessage(schedules?.unavailable)}
        </div>
      ) : null}
    </section>
  );
}

function ScheduleReconciliationSummary({
  summary,
}: {
  summary: ScheduleSummary;
}) {
  return (
    <div className="border-t px-4 py-3 text-xs text-muted-foreground">
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <span>
          Controlled:{" "}
          <span className="font-medium text-foreground">{summary.neura_controlled}</span>{" "}
        </span>
        <span>
          Adoption:{" "}
          <span className="font-medium text-foreground">
            {summary.adoption_candidates}
          </span>{" "}
        </span>
        <span>
          Needs review:{" "}
          <span className="font-medium text-foreground">{summary.needs_review}</span>{" "}
        </span>
        <span>
          Controllable:{" "}
          <span className="font-medium text-foreground">{summary.controllable}</span>{" "}
        </span>
      </div>
      <div className="mt-1">Next review: {scheduleNextReviewLabel(summary.next_review)}</div>
    </div>
  );
}

type ScheduleSummary = NonNullable<KnowledgeScheduleReconciliationResponse["summary"]>;

function scheduleSummaryForResponse(
  schedules: KnowledgeScheduleReconciliationResponse,
): ScheduleSummary {
  if (schedules.summary) return schedules.summary;
  const neuraControlled = schedules.items.filter(
    (item) => item.authority_status === "neura_controlled",
  ).length;
  const adoptionCandidates = schedules.items.filter(
    (item) => item.authority_status === "adoption_candidate",
  ).length;
  const needsReview = schedules.items.filter(
    (item) => item.authority_status === "needs_review",
  ).length;
  const observedOnly = schedules.items.filter(
    (item) => item.authority_status === "observed_only",
  ).length;
  const controllable = schedules.items.filter(
    (item) => item.control_status === "controllable",
  ).length;
  return {
    total: schedules.items.length,
    neura_controlled: neuraControlled,
    adoption_candidates: adoptionCandidates,
    needs_review: needsReview,
    observed_only: observedOnly,
    controllable,
    not_controllable: schedules.items.length - controllable,
    next_review: scheduleNextReviewForSummary({
      status: schedules.status,
      adoptionCandidates,
      needsReview,
      controlsDisabled: schedules.items.some((item) => item.control_status === "not_enabled"),
    }),
  };
}

function scheduleNextReviewForSummary({
  status,
  adoptionCandidates,
  needsReview,
  controlsDisabled,
}: {
  status: KnowledgeScheduleReconciliationResponse["status"];
  adoptionCandidates: number;
  needsReview: number;
  controlsDisabled: boolean;
}): ScheduleSummary["next_review"] {
  if (status === "not_configured") return "configure_schedule_controls";
  if (status === "unavailable") return "metadata_unavailable";
  if (needsReview > 0) return "ambiguous_matches";
  if (adoptionCandidates > 0) return "adoption_candidates";
  if (controlsDisabled) return "controls_disabled";
  return "none";
}

function ScheduleOwnershipTable({
  items,
  canControlAutomations,
  controlState,
  onControl,
}: {
  items: ScheduleOwnershipItemResponse[];
  canControlAutomations: boolean;
  controlState: Record<string, AutomationControlState | undefined>;
  onControl: (controlKey: string, action: AutomationControlAction) => void;
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Schedule</TableHead>
          <TableHead>Ownership</TableHead>
          <TableHead>Control</TableHead>
          <TableHead>Sources</TableHead>
          <TableHead>Timing</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.key}>
            <TableCell className="whitespace-normal">
              <div className="font-medium">{item.name}</div>
              <div className="text-xs text-muted-foreground">{item.scope}</div>
            </TableCell>
            <TableCell>
              <StatusBadge status={item.ownership_status} dot />
              <div className="mt-1 text-xs text-muted-foreground">
                {scheduleAuthorityLabel(item)}
              </div>
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              <ScheduleAutomationControl
                item={item}
                enabled={canControlAutomations}
                state={automationControlStateForItem(item, controlState)}
                onControl={onControl}
              />
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {item.source_labels.length ? item.source_labels.join(", ") : "General"}
            </TableCell>
            <TableCell className="whitespace-normal text-sm">
              {item.schedule || "Unscheduled"}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function ScheduleAutomationControl({
  item,
  enabled,
  state,
  onControl,
}: {
  item: ScheduleOwnershipItemResponse;
  enabled: boolean;
  state?: AutomationControlState;
  onControl: (controlKey: string, action: AutomationControlAction) => void;
}) {
  const controlKey = scheduleControlKey(item);
  const canRun = Boolean(enabled && controlKey);
  if (!controlKey) {
    return <span className="text-muted-foreground">{scheduleControlLabel(item)}</span>;
  }
  return (
    <div className="space-y-2">
      <div className="text-xs text-muted-foreground">{scheduleControlLabel(item)}</div>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={!canRun || state?.status === "loading"}
        onClick={() => onControl(controlKey, "run")}
      >
        <Play className="mr-2 size-4" />
        Run
      </Button>
      <div className="text-xs text-muted-foreground">
        {automationControlLabel(enabled, state)}
      </div>
    </div>
  );
}

function PanelHeader({
  icon: Icon,
  title,
  detail,
}: {
  icon: LucideIcon;
  title: string;
  detail: string;
}) {
  return (
    <div className="flex items-center justify-between gap-3 border-b px-4 py-3">
      <div className="flex min-w-0 items-center gap-2">
        <Icon className="size-4 shrink-0 text-muted-foreground" />
        <h2 className="truncate text-sm font-semibold">{title}</h2>
      </div>
      <span className="shrink-0 text-xs text-muted-foreground">{detail}</span>
    </div>
  );
}

function LoadingRows({ rows }: { rows: number }) {
  return (
    <div className="space-y-2 p-4">
      {Array.from({ length: rows }).map((_, index) => (
        <div
          key={index}
          className="h-10 animate-pulse rounded-md bg-muted/60"
        />
      ))}
    </div>
  );
}

function PanelError({ message }: { message: string }) {
  return (
    <div className="border-t border-surface-warning-border bg-surface-warning p-4 text-sm text-surface-warning-foreground">
      {message}
    </div>
  );
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return "No activity";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "No activity";
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function flagValue(value: boolean | undefined): string {
  if (value === undefined) return "-";
  return value ? "On" : "Off";
}

export function unavailableMetadataMessage(
  unavailable: string[] | undefined,
): string | null {
  if (!unavailable?.length) return null;
  const labels = unavailable
    .map((key) => UNAVAILABLE_METADATA_LABELS[key])
    .filter(Boolean);
  const additionalCount = unavailable.length - labels.length;
  const additional =
    additionalCount > 0
      ? `${additionalCount} additional metadata ${
          additionalCount === 1 ? "area" : "areas"
        }`
      : "";
  const visible = [...labels, additional].filter(Boolean).join(", ");
  return `Unavailable metadata: ${visible}.`;
}

function compactList(items: string[]): string {
  if (!items.length) return "None visible";
  const visible = items.slice(0, 2).join(", ");
  const remaining = items.length - 2;
  return remaining > 0 ? `${visible}, +${remaining}` : visible;
}

type DataControlStatusItem = {
  key: string;
  label: string;
  status: CapabilityStatus;
  detail: string;
};

function dataControlStatusItems({
  status,
  memoryAccess,
  memoryAccessError,
  memoryAccessLoading,
}: {
  status: KnowledgeStatusResponse | undefined;
  memoryAccess?: MemoryCredentialStatusResponse;
  memoryAccessError: unknown;
  memoryAccessLoading: boolean;
}): DataControlStatusItem[] {
  const flags = status?.flags ?? {};
  const automationsEnabled = flags.automations === true;
  const memoryAnswersEnabled = flags.memory_query === true;
  const memoryAccessStatus = dataMemoryAccessStatus({
    enabled: flags.memory_credentials === true,
    status: memoryAccess,
    error: memoryAccessError,
    isLoading: memoryAccessLoading,
  });
  return [
    {
      key: "source_refresh",
      label: "Source refresh",
      status:
        automationsEnabled && flags.source_refresh === true ? "ready" : "disabled",
      detail: "Source events",
    },
    {
      key: "memory_answers",
      label: "Memory answers",
      status: memoryAnswersEnabled
        ? (memoryCapabilityStatus(status) ?? "not_configured")
        : "disabled",
      detail: "User memory",
    },
    {
      key: "memory_access",
      label: "Memory access",
      status: memoryAccessStatus.status,
      detail: memoryAccessStatus.detail,
    },
    {
      key: "automation_control",
      label: "Automation control",
      status:
        automationsEnabled && flags.automation_control === true
          ? "ready"
          : "disabled",
      detail: "Managed runs",
    },
    {
      key: "schedule_map",
      label: "Schedule map",
      status: flags.schedule_reconciliation === true ? "available" : "disabled",
      detail: "Schedule visibility",
    },
  ];
}

function dataMemoryAccessStatus({
  enabled,
  status,
  error,
  isLoading,
}: {
  enabled: boolean;
  status?: MemoryCredentialStatusResponse;
  error: unknown;
  isLoading: boolean;
}): Pick<DataControlStatusItem, "status" | "detail"> {
  if (!enabled) {
    return { status: "disabled", detail: "Stored access metadata" };
  }
  if (error) {
    return { status: "disabled", detail: "Access status unavailable" };
  }
  if (isLoading) {
    return { status: "available", detail: "Checking access metadata" };
  }
  if (!status) {
    return { status: "not_configured", detail: "No access metadata" };
  }
  if (status.configured && !status.revoked) {
    return { status: "ready", detail: "Stored access configured" };
  }
  if (status.revoked) {
    return { status: "disabled", detail: "Stored access revoked" };
  }
  return { status: "not_configured", detail: "Stored access not configured" };
}

function conversationKindLabel(item: ConversationActivityItemResponse): string {
  if (item.kind === "slack_thread") return "Slack thread metadata";
  return "Chat metadata";
}

function briefKindLabel(kind: KnowledgeBriefsResponse["items"][number]["kind"]): string {
  if (kind === "meeting_delivery") return "Delivery metadata";
  return "Run metadata";
}

function isSourceRefreshKey(
  value: string,
): value is SourceRefreshResponse["source_key"] {
  return SOURCE_REFRESH_KEYS.has(value);
}

function memoryCapabilityStatus(
  status: KnowledgeStatusResponse | undefined,
): CapabilityStatus | undefined {
  return status?.capabilities.find((capability) => capability.key === "memory_answers")
    ?.status;
}

function memoryCapabilityDetail(status: KnowledgeStatusResponse | undefined): string | undefined {
  const detail = status?.capabilities.find(
    (capability) => capability.key === "memory_answers",
  )?.detail;
  return detail && safeMemoryReadinessDetails.has(detail) ? detail : undefined;
}

const safeMemoryReadinessDetails = new Set([
  "Memory answers are disabled.",
  "Memory answers are ready through configured Neura runtime.",
  "Memory tools are available but memory answers are not ready.",
  "Memory answers are not configured.",
  "Memory answers are ready through stored Neura credentials.",
  "Stored memory credentials loaded, but memory answers are not ready.",
  "Memory credential store is unavailable.",
  "Memory credentials are not configured.",
  "Memory credentials could not be used.",
  "Memory credential setup is incomplete.",
]);

function memoryReadinessLabel({
  canAskMemory,
  enabled,
  status,
  detail,
}: {
  canAskMemory: boolean;
  enabled: boolean;
  status?: CapabilityStatus;
  detail?: string;
}): string {
  if (canAskMemory) return "Answers use your Neura identity.";
  if (detail && status !== undefined) return detail;
  if (!enabled || status === "disabled") return "Memory answers are currently unavailable.";
  if (status === "not_configured") return "Memory answers are not configured.";
  if (status === "available") return "Memory answers are not ready yet.";
  return "Memory status is loading.";
}

function memoryCredentialStatus(
  status: MemoryCredentialStatusResponse,
): string {
  if (status.configured && !status.revoked) return "configured";
  if (status.revoked) return "revoked";
  return "not_configured";
}

function memoryCredentialStatusLabel(
  status: MemoryCredentialStatusResponse,
): string {
  if (status.configured && !status.revoked) return "Stored access configured";
  if (status.revoked) return "Stored access revoked";
  return "Stored access not configured";
}

function memoryCredentialStatusTone(
  status: MemoryCredentialStatusResponse,
): StatusTone {
  if (status.configured && !status.revoked) return "success";
  if (status.revoked) return "warning";
  return "neutral";
}

function memoryCredentialFieldLabel(
  status: MemoryCredentialStatusResponse,
): string {
  return status.token_url_configured && status.scope_configured
    ? "Complete"
    : "Incomplete";
}

function memoryCredentialMetadataTime(
  status: MemoryCredentialStatusResponse,
): string {
  return formatDateTime(status.revoked_at ?? status.updated_at);
}

function memoryCredentialIdentifierLabel(suffix: string | null): string {
  if (!suffix || !/^[A-Za-z0-9_-]{1,12}$/.test(suffix)) return "Hidden";
  return `...${suffix}`;
}

function memoryAccessPolicyCopy(
  item: NonNullable<MemoryCredentialStatusResponse["policy_requirements"]>[number],
): { label: string; status: string; detail: string } | null {
  const copies: Record<string, { label: string; status: string; detail: string }> = {
    "credential_provisioning:ready": {
      label: "Credential provisioning",
      status: "ready",
      detail: "Stored access is configured.",
    },
    "credential_provisioning:needs_setup": {
      label: "Credential provisioning",
      status: "needs_setup",
      detail: "Store approved access before enabling memory answers.",
    },
    "timeout_posture:ready": {
      label: "Timeout posture",
      status: "ready",
      detail: "Memory answers use Neura request timeouts.",
    },
    "audit_trail:ready": {
      label: "Audit trail",
      status: "ready",
      detail: "Control activity metadata is available.",
    },
    "audit_trail:needs_review": {
      label: "Audit trail",
      status: "needs_review",
      detail: "Control activity metadata is not visible.",
    },
    "data_residency:needs_review": {
      label: "Data residency",
      status: "needs_review",
      detail: "Allowed memory persistence still needs approval.",
    },
    "data_residency:ready": {
      label: "Data residency",
      status: "ready",
      detail: "Approved Neura residency boundary is in effect.",
    },
  };
  return copies[`${item.key}:${item.status}`] ?? null;
}

function memoryPolicyNextReviewLabel(status: MemoryPolicySummary["next_review"]): string {
  const labels: Record<MemoryPolicySummary["next_review"], string> = {
    none: "None",
    credential_setup: "Store approved access",
    audit_review: "Confirm audit metadata",
    data_residency_review: "Approve memory persistence boundary",
    policy_review: "Review policy readiness",
  };
  return labels[status];
}

function memoryCredentialControlLabel(
  state: MemoryCredentialControlState,
): string {
  if (state.status === "loading") return "Revoking stored access...";
  if (state.status === "ready") {
    return state.result.revoked
      ? "Stored access revoked."
      : "No active stored access was available to revoke.";
  }
  if (state.status === "error") return state.message;
  return "Revoke only removes stored access metadata.";
}

function memoryCredentialControlErrorMessage(error: unknown): string {
  if (error instanceof KnowledgeApiError) {
    if (error.status === 401 || error.status === 403) return "Admin access required";
    if (error.status === 503) return "Memory access controls unavailable";
    return "Memory access command failed";
  }
  if (error instanceof Error && error.message === "Failed to fetch") {
    return "Memory access controls unavailable";
  }
  return "Memory access metadata unavailable";
}

function sourceRefreshControlLabel(
  sourceKey: string,
  enabled: boolean,
  state?: SourceRefreshState,
): string {
  if (!isSourceRefreshKey(sourceKey)) return "No control available";
  if (state?.status === "loading") return "Queueing refresh...";
  if (state?.status === "error") return state.message;
  if (state?.status === "ready") return sourceRefreshResultLabel(state.result);
  return enabled ? "Ready to queue" : "Controls off";
}

function sourceRefreshResultLabel(result: SourceRefreshResponse): string {
  if (result.status === "queued") {
    return result.enqueued ? "Refresh queued" : "Refresh created";
  }
  const labels: Record<SourceRefreshResponse["status"], string> = {
    queued: "Refresh queued",
    not_configured: "Controls not configured",
    not_found: "No refresh automation",
    not_authorized: "Not authorized",
    ambiguous: "Multiple matches",
    unavailable: "Temporarily unavailable",
  };
  return labels[result.status];
}

function sourceRefreshAllControlLabel(
  controlsEnabled: boolean,
  hasRefreshableSources: boolean,
  state: SourceRefreshAllState,
): string {
  if (state.status === "loading") return "Queueing source refreshes...";
  if (state.status === "error") return state.message;
  if (state.status === "ready") return sourceRefreshAllResultLabel(state.results);
  if (!controlsEnabled) return "Controls off";
  if (!hasRefreshableSources) return "No refreshable sources visible";
  return "Ready to queue all refreshable sources";
}

function sourceRefreshAllResultLabel(results: SourceRefreshResponse[]): string {
  if (!results.length) return "No source refreshes returned";
  const queued = results.filter((result) => result.status === "queued").length;
  const unavailable = results.filter((result) =>
    ["not_configured", "unavailable"].includes(result.status),
  ).length;
  const needsAttention = results.length - queued - unavailable;
  const parts = [`${queued} queued`];
  if (needsAttention) parts.push(`${needsAttention} need attention`);
  if (unavailable) parts.push(`${unavailable} unavailable`);
  return `Source refresh: ${parts.join(", ")}`;
}

function sourceRefreshErrorMessage(error: unknown): string {
  if (error instanceof KnowledgeApiError) {
    if (error.status === 401 || error.status === 403) return "Not authorized";
    if (error.status === 503) return "Controls unavailable";
    return "Refresh not queued";
  }
  if (error instanceof Error && error.message === "Failed to fetch") {
    return "Controls unavailable";
  }
  return "Refresh not queued";
}

function scheduleControlKey(
  item: ScheduleOwnershipItemResponse,
): string | undefined {
  if (item.control_status !== "controllable") return undefined;
  return item.control_key ?? undefined;
}

function automationControlStateForItem(
  item: ScheduleOwnershipItemResponse,
  state: Record<string, AutomationControlState | undefined>,
): AutomationControlState | undefined {
  const controlKey = scheduleControlKey(item);
  return controlKey ? state[controlKey] : undefined;
}

function automationControlLabel(
  enabled: boolean,
  state?: AutomationControlState,
): string {
  if (state?.status === "loading") return "Queueing run...";
  if (state?.status === "error") return state.message;
  if (state?.status === "ready") return automationControlResultLabel(state.result);
  return enabled ? "Ready to run" : "Controls off";
}

function automationControlResultLabel(result: AutomationControlResponse): string {
  if (result.status === "queued") {
    return result.enqueued ? "Run queued" : "Run created";
  }
  const labels: Record<AutomationControlResponse["status"], string> = {
    queued: "Run queued",
    updated: "Automation updated",
    not_configured: "Controls not configured",
    not_found: "Automation not found",
    not_authorized: "Not authorized",
    unavailable: "Temporarily unavailable",
  };
  return labels[result.status];
}

function automationControlErrorMessage(error: unknown): string {
  if (error instanceof KnowledgeApiError) {
    if (error.status === 401 || error.status === 403) return "Not authorized";
    if (error.status === 503) return "Controls unavailable";
    return "Command not queued";
  }
  if (error instanceof Error && error.message === "Failed to fetch") {
    return "Controls unavailable";
  }
  return "Command not queued";
}

function scheduleControlLabel(item: ScheduleOwnershipItemResponse): string {
  if (item.control_status === "controllable") {
    return "Managed by Neura";
  }
  const labels: Record<string, string> = {
    visible_only: "Not controllable yet",
    not_enabled: "Controls off",
    not_configured: "Schedule controls not configured",
    unavailable: "Schedule metadata unavailable",
    ambiguous: `${item.automation_match_count} automation matches`,
  };
  return labels[item.control_status] ?? item.control_status;
}

function scheduleAuthorityLabel(item: ScheduleOwnershipItemResponse): string {
  const labels: Record<string, string> = {
    neura_controlled: "Neura controlled",
    observed_only: "Observed only",
    adoption_candidate: "Adoption candidate",
    needs_review: "Needs review",
  };
  return labels[item.authority_status] ?? item.authority_status;
}

function scheduleNextReviewLabel(
  status: ScheduleSummary["next_review"],
): string {
  const labels: Record<ScheduleSummary["next_review"], string> = {
    none: "None",
    adoption_candidates: "Decide schedule adoption",
    ambiguous_matches: "Resolve duplicate matches",
    configure_schedule_controls: "Configure schedule controls",
    metadata_unavailable: "Restore schedule metadata",
    controls_disabled: "Enable controls if run actions are needed",
  };
  return labels[status];
}

function reviewErrorMessage(error: unknown): string {
  if (isKnowledgeDisabled(error)) {
    return "Review queue is currently unavailable.";
  }
  return errorMessage(error);
}

function scheduleErrorMessage(error: unknown): string {
  if (isKnowledgeDisabled(error)) {
    return "Schedule ownership is currently unavailable.";
  }
  return errorMessage(error);
}

function errorMessage(error: unknown): string {
  if (error && typeof error === "object" && "detail" in error) {
    return String((error as KnowledgeApiError).detail);
  }
  if (error instanceof Error) return error.message;
  return "Unable to load intelligence metadata.";
}
