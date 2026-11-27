"use client";

import { useCallback, useMemo, useState } from "react";

import {
  InquiriesTable,
  InquiriesTableSkeleton,
} from "@/components/inquiries/InquiriesTable";
import { InquiryDetailPanel } from "@/components/inquiries/InquiryDetailPanel";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { DataLoadError } from "@/components/ui/data-load-error";
import { EmptyState } from "@/components/ui/empty-state";
import { Select } from "@/components/ui/select";
import {
  INQUIRIES_PAGE_SIZE,
  useWebsiteInquiries,
  type WebsiteInquiry,
  type WebsiteInquiryFormType,
  type WebsiteInquiryProcessingStatus,
} from "@/lib/api/website-inquiries";
const STATUS_FILTERS: { value: WebsiteInquiryProcessingStatus | null; label: string }[] = [
  { value: null, label: "All" },
  { value: "pending", label: "Pending" },
  { value: "snapshot_done", label: "Snapshot ready" },
  { value: "snapshot_skipped", label: "No snapshot" },
  { value: "snapshot_failed", label: "Snapshot failed" },
];

const FORM_FILTERS: { value: WebsiteInquiryFormType | null; label: string }[] = [
  { value: null, label: "All forms" },
  { value: "demo", label: "Demo" },
  { value: "contact", label: "Contact" },
];

/**
 * Website inquiries — the leads the abhirupghosh.com demo / contact forms
 * produce (project 030, ADR-0028).
 *
 * Paging is composed client-side the way `/transcripts` and `/repos`
 * do it: the SWR key is the page's `offset`, so each page caches
 * independently and "Load more" just appends. Changing a filter resets
 * the accumulator rather than trying to reconcile it.
 */
export default function InquiriesPage() {
  const [status, setStatus] = useState<WebsiteInquiryProcessingStatus | null>(null);
  const [formType, setFormType] = useState<WebsiteInquiryFormType | null>(null);
  const [offset, setOffset] = useState(0);
  const [loadedPages, setLoadedPages] = useState<WebsiteInquiry[]>([]);
  const [selected, setSelected] = useState<WebsiteInquiry | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);

  const { data, error, isLoading, isValidating, mutate } = useWebsiteInquiries({
    limit: INQUIRIES_PAGE_SIZE,
    offset,
    status,
    formType,
  });

  // Rows already paged in, plus whatever the current page returned.
  // De-duped by id so a row that shifted between pages (a new inquiry
  // arriving mid-scroll) renders once rather than twice.
  const inquiries = useMemo(() => {
    const seen = new Set<string>();
    const out: WebsiteInquiry[] = [];
    for (const row of [...loadedPages, ...(data?.inquiries ?? [])]) {
      if (seen.has(row.id)) continue;
      seen.add(row.id);
      out.push(row);
    }
    return out;
  }, [loadedPages, data]);

  const resetPaging = useCallback(() => {
    setOffset(0);
    setLoadedPages([]);
  }, []);

  const applyStatus = useCallback(
    (next: WebsiteInquiryProcessingStatus | null) => {
      setStatus(next);
      resetPaging();
    },
    [resetPaging],
  );

  const applyFormType = useCallback(
    (next: WebsiteInquiryFormType | null) => {
      setFormType(next);
      resetPaging();
    },
    [resetPaging],
  );

  const loadMore = useCallback(() => {
    if (!data?.next_offset) return;
    setLoadedPages(inquiries);
    setOffset(data.next_offset);
  }, [data, inquiries]);

  const openInquiry = useCallback((inquiry: WebsiteInquiry) => {
    setSelected(inquiry);
    setPanelOpen(true);
  }, []);

  const total = data?.total ?? 0;
  const hasRows = inquiries.length > 0;
  const showSkeleton = isLoading && !hasRows;
  const isEmpty = !isLoading && !error && !hasRows;
  const isFiltered = status !== null || formType !== null;
  // A failed "Load more" must not throw away the rows already on screen —
  // it fails only the page being fetched. The full-screen error is for the
  // case where there is genuinely nothing to show.
  const showFullScreenError = Boolean(error) && !hasRows;
  const showInlineError = Boolean(error) && hasRows;

  return (
    <div className="mx-auto flex w-full max-w-[1280px] flex-1 flex-col gap-6">
      <PageHeader
        title="Inquiries"
        className="border-foreground/70"
        descriptionClassName="text-foreground"
        description="Demo and contact requests, newest first."
        actions={
          total > 0 ? (
            <p className="feel-tabular text-body-sm text-muted-foreground">
              {total} {total === 1 ? "inquiry" : "inquiries"}
            </p>
          ) : null
        }
      />

      {hasRows || isFiltered ? (
        <div className="grid w-full grid-cols-2 gap-4 sm:max-w-md">
          <FilterSelect
            label="Status"
            options={STATUS_FILTERS.map((option) => ({
              value: option.value ?? "all",
              label: option.label,
            }))}
            value={status ?? "all"}
            onChange={(next) =>
              applyStatus(next === "all" ? null : (next as WebsiteInquiryProcessingStatus))
            }
          />
          <FilterSelect
            label="Form"
            options={FORM_FILTERS.map((option) => ({
              value: option.value ?? "all",
              label: option.label,
            }))}
            value={formType ?? "all"}
            onChange={(next) =>
              applyFormType(next === "all" ? null : (next as WebsiteInquiryFormType))
            }
          />
        </div>
      ) : null}

      {showFullScreenError ? (
        <DataLoadError
          what="website inquiries"
          detail={`${error?.status}`}
          onRetry={() => void mutate()}
        />
      ) : showSkeleton ? (
        <InquiriesTableSkeleton />
      ) : isEmpty ? (
        <div className="flex flex-col gap-4">
        <EmptyState
          variant="bare"
          className="w-full py-0"
          title={isFiltered ? "No inquiries match this filter" : "No inquiries yet"}
          description={
            isFiltered ? (
              "Try a different status or form type."
            ) : (
              <span className="text-foreground">
                The form is live.
              </span>
            )
          }
          action={
            isFiltered ? (
              <Button
                size="sm"
                variant="outline-strong"
                onClick={() => {
                  setStatus(null);
                  setFormType(null);
                  resetPaging();
                }}
              >
                Clear filters
              </Button>
            ) : (
              <Button
                variant="outline-strong"
                size="sm"
                nativeButton={false}
                render={<a href="https://abhirupghosh.com/book-a-demo" />}
              >
                Open the form
              </Button>
            )
          }
        />
        {isFiltered ? null : (
          <p className="rounded-lg border border-foreground/70 bg-card px-4 py-4 text-sm text-foreground">
            A row here is a name, a company, and the message they sent.
          </p>
        )}
        </div>
      ) : (
        <>
          <InquiriesTable
            inquiries={inquiries}
            activeId={panelOpen ? selected?.id : null}
            onSelect={openInquiry}
          />
          {(data?.next_offset != null || showInlineError) && (
            <div className="flex flex-col items-center gap-2">
              {showInlineError && (
                <p role="alert" className="text-sm text-surface-error-foreground">
                  Couldn&rsquo;t load more inquiries ({error?.status}). The rows
                  above are still good.
                </p>
              )}
              <Button
                onClick={showInlineError ? () => void mutate() : loadMore}
                variant="outline"
                size="sm"
                disabled={isValidating}
                className="feel-press"
              >
                {isValidating
                  ? "Loading…"
                  : showInlineError
                    ? "Try again"
                    : "Load more"}
              </Button>
            </div>
          )}
        </>
      )}

      <InquiryDetailPanel
        inquiry={selected}
        open={panelOpen}
        onOpenChange={setPanelOpen}
      />
    </div>
  );
}

function FilterSelect({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { value: string; label: string }[];
  value: string;
  onChange: (next: string) => void;
}) {
  // One field per facet. The long pipeline statuses stay in the menu, so a
  // phone does not wrap five chips above an empty list.
  return (
    <label className="flex min-w-0 flex-col gap-2 text-sm font-medium text-foreground">
      {label}
      <Select
        aria-label={label}
        variant="contrast"
        className="max-md:min-h-11"
        value={value}
        options={options}
        onValueChange={(next) => {
          if (typeof next === "string") onChange(next);
        }}
      />
    </label>
  );
}
