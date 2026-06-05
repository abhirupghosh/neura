"use client";

import { useEffect, useMemo, useState, useCallback, useRef, useReducer } from "react";
import { Bot, LayoutGrid, RefreshCw, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { getLinearBoard, moveLinearIssue, syncLinearProject } from "@/lib/api";
import type {
  LinearBoardSummaryColumn,
  LinearBoardSummaryResponse,
  LinearIssueSummary,
} from "@/lib/types";
import {
  binAgentColumns,
  readColumnMode,
  useProjectAgentBoard,
  writeColumnMode,
  type ColumnMode,
  type IssueOverlay,
} from "@/lib/api/agent-orchestrator";
import { useIsMobile } from "@/hooks/use-is-mobile";
import { KanbanColumn } from "./kanban-column";
import { IssueDetailPanel } from "./issue-detail-panel";
import { CreateIssueDialog } from "./create-issue-dialog";

interface KanbanBoardProps {
  projectId: string;
}
const BOARD_COLUMN_LIMIT = 50;

/**
 * Synthetic ``LinearWorkflowState`` for the five Agent-activity columns.
 * The column shell renders by id + name + color, so we mint a fake
 * state per Agent-activity bucket and feed it through the existing
 * KanbanColumn component without invasive prop changes.
 */
function agentStateFor(
  id: string,
  name: string,
  color: string,
  position: number
) {
  return { id, name, type: "agent_activity", position, color };
}

// ---------------------------------------------------------------------------
// Fetch-state machine (board + loading + syncing + error move together)
// ---------------------------------------------------------------------------
type FetchState = {
  board: LinearBoardSummaryResponse | null;
  /** True until the first fetch resolves (success or error). */
  loading: boolean;
  /** True while an explicit sync request is in-flight or the server reports syncing. */
  syncing: boolean;
  error: string | null;
};

type FetchAction =
  | { type: "FETCH_SUCCESS"; board: LinearBoardSummaryResponse }
  | { type: "FETCH_ERROR"; message: string }
  | { type: "SYNC_START" }
  | { type: "SYNC_CLEAR_OPTIMISTIC" }
  | { type: "POLL_SUCCESS"; board: LinearBoardSummaryResponse }
  | { type: "OPTIMISTIC_MOVE"; issueId: string; stateId: string };

const initialFetchState: FetchState = {
  board: null,
  loading: true,
  syncing: false,
  error: null,
};

function fetchReducer(state: FetchState, action: FetchAction): FetchState {
  switch (action.type) {
    case "FETCH_SUCCESS":
      return { ...state, board: action.board, loading: false, error: null };
    case "FETCH_ERROR":
      return { ...state, loading: false, error: action.message };
    case "SYNC_START":
      return { ...state, syncing: true };
    case "SYNC_CLEAR_OPTIMISTIC":
      return { ...state, syncing: false };
    case "POLL_SUCCESS": {
      const donesyncing = !action.board.syncing;
      return {
        ...state,
        board: action.board,
        syncing: donesyncing ? false : state.syncing,
      };
    }
    case "OPTIMISTIC_MOVE": {
      if (!state.board) return state;
      const { issueId, stateId } = action;
      const newColumns = state.board.columns.map((col) => ({
        ...col,
        issues: col.issues.filter((i) => i.id !== issueId),
      }));
      const issue = state.board.columns
        .flatMap((c) => c.issues)
        .find((i) => i.id === issueId);
      if (issue) {
        const targetCol = newColumns.find((c) => c.state.id === stateId);
        if (targetCol) {
          targetCol.issues.push({ ...issue, state_id: stateId });
        }
      }
      return { ...state, board: { ...state.board, columns: newColumns } };
    }
    default:
      return state;
  }
}

export function KanbanBoard({ projectId }: KanbanBoardProps) {
  const [fetchState, dispatch] = useReducer(fetchReducer, initialFetchState);
  const { board, loading, syncing, error } = fetchState;

  const [selectedIssue, setSelectedIssue] = useState<LinearIssueSummary | null>(null);
  const [activeColumnIndex, setActiveColumnIndex] = useState(0);
  // Lazy-init from localStorage. The initializer fires once per mount;
  // SSR falls back to ``linear_states`` so the markup stays
  // deterministic across server + client renders.
  const [columnMode, setColumnMode] = useState<ColumnMode>(() =>
    typeof window === "undefined" ? "linear_states" : readColumnMode()
  );
  const isMobile = useIsMobile();
  const scrollerRef = useRef<HTMLDivElement>(null);

  const handleColumnModeChange = useCallback((next: ColumnMode) => {
    setColumnMode(next);
    writeColumnMode(next);
  }, []);

  // SWR-powered orchestrator overlay. Polls every 15s. The overlay map
  // is keyed by Linear issue id so KanbanColumn can look up each card.
  const { data: agentBoard } = useProjectAgentBoard(projectId);
  const overlays = useMemo<Record<string, IssueOverlay>>(() => {
    const m: Record<string, IssueOverlay> = {};
    for (const row of agentBoard?.issues ?? []) {
      m[row.issue.id] = row.overlay;
    }
    return m;
  }, [agentBoard]);

  const fetchBoard = useCallback(async () => {
    try {
      const data = await getLinearBoard(projectId, {
        view: "summary",
        perColumnLimit: BOARD_COLUMN_LIMIT,
      });
      dispatch({ type: "FETCH_SUCCESS", board: data });
    } catch (err) {
      dispatch({
        type: "FETCH_ERROR",
        message: err instanceof Error ? err.message : "Failed to load board",
      });
    }
  }, [projectId]);

  useEffect(() => {
    fetchBoard();
  }, [fetchBoard]);

  // Auto-poll when a sync is in progress (either optimistic flag or server-reported)
  const isSyncing = syncing || (board?.syncing ?? false);
  useEffect(() => {
    if (!isSyncing) return;
    const interval = setInterval(async () => {
      try {
        const data = await getLinearBoard(projectId, {
          view: "summary",
          perColumnLimit: BOARD_COLUMN_LIMIT,
        });
        dispatch({ type: "POLL_SUCCESS", board: data });
      } catch {
        // keep polling — sync may still be running
      }
    }, 5000);
    return () => clearInterval(interval);
  }, [isSyncing, projectId]);

  const handleDrop = async (issueId: string, stateId: string) => {
    if (!board) return;

    // Optimistic update
    dispatch({ type: "OPTIMISTIC_MOVE", issueId, stateId });

    try {
      await moveLinearIssue(issueId, { state_id: stateId });
    } catch {
      // Revert on error
      void fetchBoard();
    }
  };

  const handleSync = async () => {
    dispatch({ type: "SYNC_START" });
    try {
      await syncLinearProject(projectId);
      // isSyncing derives from board?.syncing; once board refreshes the
      // auto-poll will clear the syncing flag when the server is done.
      await fetchBoard();
    } catch (err) {
      dispatch({
        type: "FETCH_ERROR",
        message: err instanceof Error ? err.message : "Sync failed",
      });
      dispatch({ type: "SYNC_CLEAR_OPTIMISTIC" });
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="size-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-surface-error-foreground">Error loading board</h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={fetchBoard} className="mt-4" size="sm">
          Retry
        </Button>
      </div>
    );
  }

  if (!board || board.columns.length === 0) {
    return (
      <EmptyState
        icon={TriangleAlert}
        title="No board data"
        description="Connect a Linear team in project settings and sync to see the board."
        action={
          <Button onClick={handleSync} size="sm" disabled={isSyncing}>
            <RefreshCw className={`mr-2 size-4 ${isSyncing ? "animate-spin" : ""}`} />
            {isSyncing ? "Syncing…" : "Sync Now"}
          </Button>
        }
      />
    );
  }

  // Build the column list the board will render — either the Linear
  // workflow states (legacy behaviour) or the five Agent-activity
  // buckets. Both shapes converge on ``LinearBoardColumn`` so the
  // existing KanbanColumn / MobileKanbanCarousel components don't need
  // to know which mode they're in.
  const columnsToRender: LinearBoardSummaryColumn[] =
    columnMode === "agent_activity" && agentBoard
      ? binAgentColumns(agentBoard.issues).map((c, i) => ({
          state: agentStateFor(c.id, c.name, c.color, i),
          issues: c.issues.map(
            (r): LinearIssueSummary => ({
              id: r.issue.id,
              identifier: r.issue.identifier,
              title: r.issue.title,
              state_id: r.issue.state_id,
              state_name: r.issue.state_name,
              state_type: r.issue.state_type,
              assignee_id: r.issue.assignee_id,
              assignee_name: r.issue.assignee_name,
              priority: r.issue.priority,
              project_id: r.issue.project_id,
              team_id: r.issue.team_id,
              labels_json: r.issue.labels_json,
              url: r.issue.url,
              sort_order: r.issue.sort_order,
              created_at: r.issue.created_at,
              updated_at: r.issue.updated_at,
            })
          ),
        }))
      : board.columns;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Board</h2>
        <div className="flex items-center gap-2">
          <fieldset
            className="inline-flex rounded-md border bg-muted/40 p-0.5"
            data-testid="kanban-column-mode-toggle"
          >
            <legend className="sr-only">Board column mode</legend>
            <button
              type="button"
              onClick={() => handleColumnModeChange("linear_states")}
              data-active={columnMode === "linear_states"}
              aria-pressed={columnMode === "linear_states"}
              className={`flex h-8 items-center gap-1.5 rounded px-2 text-xs font-medium transition-colors ${
                columnMode === "linear_states"
                  ? "bg-background text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
              title="Group by Linear workflow states"
            >
              <LayoutGrid className="size-3.5" />
              Linear
            </button>
            <button
              type="button"
              onClick={() => handleColumnModeChange("agent_activity")}
              data-active={columnMode === "agent_activity"}
              aria-pressed={columnMode === "agent_activity"}
              className={`flex h-8 items-center gap-1.5 rounded px-2 text-xs font-medium transition-colors ${
                columnMode === "agent_activity"
                  ? "bg-background text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
              title="Group by agent activity (Open / Claimed / In Progress / Awaiting Human / Done)"
            >
              <Bot className="size-3.5" />
              Agents
            </button>
          </fieldset>
          <CreateIssueDialog projectId={projectId} onCreated={() => fetchBoard()} />
          <Button
            variant="outline"
            size="sm"
            onClick={handleSync}
            disabled={isSyncing}
          >
            <RefreshCw className={`mr-2 size-4 ${isSyncing ? "animate-spin" : ""}`} />
            {isSyncing ? "Syncing..." : "Sync"}
          </Button>
        </div>
      </div>

      {isMobile ? (
        <MobileKanbanCarousel
          columns={columnsToRender}
          activeIndex={activeColumnIndex}
          onActiveIndexChange={setActiveColumnIndex}
          onIssueClick={setSelectedIssue}
          onDrop={handleDrop}
          scrollerRef={scrollerRef}
          overlays={overlays}
        />
      ) : (
        <div className="flex gap-4 overflow-x-auto pb-4">
          {columnsToRender.map((col) => (
            <KanbanColumn
              key={col.state.id}
              state={col.state}
              issues={col.issues}
              onIssueClick={setSelectedIssue}
              onDrop={handleDrop}
              overlays={overlays}
              total={col.total}
            />
          ))}
        </div>
      )}

      {selectedIssue && (
        <IssueDetailPanel
          issue={selectedIssue}
          projectId={projectId}
          onClose={() => setSelectedIssue(null)}
          onUpdate={() => fetchBoard()}
        />
      )}
    </div>
  );
}

interface MobileKanbanCarouselProps {
  columns: LinearBoardSummaryColumn[];
  activeIndex: number;
  onActiveIndexChange: (index: number) => void;
  onIssueClick: (issue: LinearIssueSummary) => void;
  onDrop: (issueId: string, stateId: string) => void;
  scrollerRef: React.RefObject<HTMLDivElement | null>;
  overlays?: Record<string, IssueOverlay>;
}

function MobileKanbanCarousel({
  columns,
  activeIndex,
  onActiveIndexChange,
  onIssueClick,
  onDrop,
  scrollerRef,
  overlays,
}: MobileKanbanCarouselProps) {
  // Track scroll position on the snap container and translate it into a
  // discrete column index for the indicator pills. Using `scroll-snap-type:
  // x mandatory` on the parent + `scroll-snap-align: center` on each column
  // keeps the swipe gesture native (no JS touch handlers needed) while still
  // giving us the active index for the indicator UI.
  const handleScroll = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    const width = el.clientWidth;
    if (width <= 0) return;
    const next = Math.round(el.scrollLeft / width);
    if (next !== activeIndex && next >= 0 && next < columns.length) {
      onActiveIndexChange(next);
    }
  }, [activeIndex, columns.length, onActiveIndexChange, scrollerRef]);

  const goToColumn = useCallback(
    (index: number) => {
      const el = scrollerRef.current;
      if (!el) return;
      el.scrollTo({ left: index * el.clientWidth, behavior: "smooth" });
      onActiveIndexChange(index);
    },
    [onActiveIndexChange, scrollerRef]
  );

  return (
    <div className="space-y-3" data-testid="kanban-mobile-carousel">
      {/* Column indicator pills */}
      <div
        className="flex flex-wrap items-center justify-center gap-2"
        data-testid="kanban-column-indicators"
      >
        {columns.map((col, i) => {
          const active = i === activeIndex;
          const visibleCount = col.issues.length;
          const totalCount = col.total ?? visibleCount;
          const countLabel =
            totalCount > visibleCount ? `${visibleCount}/${totalCount}` : String(visibleCount);
          return (
            <button
              key={col.state.id}
              type="button"
              onClick={() => goToColumn(i)}
              aria-label={`Go to ${col.state.name} column (${i + 1} of ${columns.length})`}
              aria-current={active ? "true" : undefined}
              data-active={active ? "true" : "false"}
              className={`flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                active
                  ? "bg-primary text-primary-foreground"
                  : "bg-muted text-muted-foreground"
              }`}
            >
              <span className="flex items-center gap-1.5">
                {col.state.color && (
                  <span
                    className="inline-block size-2 rounded-full"
                    style={{ backgroundColor: col.state.color }}
                  />
                )}
                <span>{col.state.name}</span>
                <span className="opacity-70">({countLabel})</span>
              </span>
            </button>
          );
        })}
      </div>

      {/* Position label e.g. "2 of 5" */}
      <p
        className="text-center text-xs text-muted-foreground"
        data-testid="kanban-column-position"
      >
        Column {Math.min(activeIndex + 1, columns.length)} of {columns.length}
      </p>

      {/* Scroll-snap carousel: ONE column visible at a time, swipe between */}
      <div
        ref={scrollerRef}
        onScroll={handleScroll}
        className="-mx-4 flex snap-x snap-mandatory overflow-x-auto pb-4 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        data-testid="kanban-mobile-scroller"
      >
        {columns.map((col) => (
          <div
            key={col.state.id}
            className="w-full shrink-0 snap-center px-4"
            data-testid="kanban-mobile-column"
            data-column-id={col.state.id}
          >
            <KanbanColumn
              state={col.state}
              issues={col.issues}
              onIssueClick={onIssueClick}
              onDrop={onDrop}
              fullWidth
              overlays={overlays}
              total={col.total}
            />
          </div>
        ))}
      </div>
    </div>
  );
}
