"use client";

import { CheckCircle2, AlertTriangle, MessageCircle } from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { useTicketTimeline } from "@/lib/api/agent-orchestrator";

interface Props {
  /** Pass ``null`` to keep the drawer closed (also pauses SWR polling). */
  linearIssueId: string | null;
  onClose: () => void;
}

/**
 * Right-side detail drawer for one Linear ticket. Renders the
 * agent-orchestrator timeline:
 *
 * - Progress entries with mirror-state icons
 *   (``mirrored_to_linear`` / ``mirrored_to_slack`` flags).
 * - Open clarification questions with a Slack link.
 * - Recent learnings recorded during this ticket's claim history.
 *
 * Data comes from ``/api/proxy/tickets/{id}/timeline`` (SWR, 15s
 * poll). Closing the drawer flips ``linearIssueId`` to ``null`` which
 * tells SWR to drop the subscription.
 */
export function AgentOrchestratorDetailDrawer({ linearIssueId, onClose }: Props) {
  const { data, isLoading } = useTicketTimeline(linearIssueId);
  const open = linearIssueId !== null;

  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <SheetContent
        side="right"
        className="w-full max-w-md sm:max-w-lg overflow-y-auto"
      >
        <SheetHeader>
          <SheetTitle>
            <span className="text-xs text-muted-foreground">Ticket timeline</span>
            <br />
            <span className="text-base">{linearIssueId ?? ""}</span>
          </SheetTitle>
        </SheetHeader>

        {isLoading && (
          <div className="flex items-center justify-center py-12">
            <div className="h-6 w-6 animate-spin rounded-full border-4 border-primary border-t-transparent" />
          </div>
        )}

        {data && (
          <div className="mt-4 space-y-6">
            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Progress ({data.progress.length})
              </h3>
              <ol className="space-y-2">
                {data.progress.length === 0 && (
                  <li className="text-sm text-muted-foreground">
                    No progress entries yet.
                  </li>
                )}
                {data.progress.map((p) => (
                  <li
                    key={p.id}
                    className="rounded-md border bg-card p-3 text-sm"
                    data-testid="timeline-progress-entry"
                  >
                    <div className="flex items-start gap-2">
                      <div className="flex shrink-0 flex-col items-center gap-0.5 pt-0.5">
                        {p.mirrored_to_linear ? (
                          <CheckCircle2
                            className="h-3.5 w-3.5 text-green-600"
                            aria-label="Mirrored to Linear"
                          />
                        ) : (
                          <AlertTriangle
                            className="h-3.5 w-3.5 text-amber-500"
                            aria-label="Linear mirror skipped"
                          />
                        )}
                        {p.mirrored_to_slack ? (
                          <CheckCircle2
                            className="h-3.5 w-3.5 text-green-600"
                            aria-label="Mirrored to Slack"
                          />
                        ) : (
                          <AlertTriangle
                            className="h-3.5 w-3.5 text-amber-500"
                            aria-label="Slack mirror skipped"
                          />
                        )}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="font-medium">{p.summary}</p>
                        {p.details && (
                          <p className="mt-0.5 text-xs text-muted-foreground whitespace-pre-wrap">
                            {p.details}
                          </p>
                        )}
                        <p className="mt-1 text-[10px] uppercase tracking-wider text-muted-foreground">
                          {new Date(p.created_at).toLocaleString()}
                        </p>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </section>

            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Open Questions ({data.open_questions.length})
              </h3>
              <ol className="space-y-2">
                {data.open_questions.length === 0 && (
                  <li className="text-sm text-muted-foreground">
                    No open questions.
                  </li>
                )}
                {data.open_questions.map((q) => (
                  <li
                    key={q.question_id}
                    className="rounded-md border border-amber-500/30 bg-amber-500/5 p-3 text-sm"
                    data-testid="timeline-open-question"
                  >
                    <div className="flex items-start gap-2">
                      <MessageCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                      <div className="flex-1 min-w-0">
                        <p className="font-medium">{q.prompt}</p>
                        <p className="mt-1 flex items-center gap-2 text-[10px] uppercase tracking-wider text-muted-foreground">
                          <span>{new Date(q.created_at).toLocaleString()}</span>
                          {q.slack_message_ts && (
                            <span className="text-primary underline">
                              Answer in Slack
                            </span>
                          )}
                        </p>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </section>

            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                Recent learnings ({data.learnings.length})
              </h3>
              <ol className="space-y-2">
                {data.learnings.length === 0 && (
                  <li className="text-sm text-muted-foreground">
                    No learnings recorded yet.
                  </li>
                )}
                {data.learnings.map((lr) => (
                  <li
                    key={lr.id}
                    className="rounded-md border bg-card p-3 text-sm"
                    data-testid="timeline-learning-entry"
                  >
                    <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                      {lr.kind} · {lr.severity}
                    </p>
                    {lr.title && <p className="mt-0.5 font-medium">{lr.title}</p>}
                    <p className="mt-0.5 text-sm whitespace-pre-wrap">{lr.body}</p>
                    {lr.tags.length > 0 && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {lr.tags.map((t) => (
                          <span
                            key={t}
                            className="inline-flex items-center rounded bg-muted px-1.5 py-0.5 text-[10px]"
                          >
                            {t}
                          </span>
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ol>
            </section>
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}
