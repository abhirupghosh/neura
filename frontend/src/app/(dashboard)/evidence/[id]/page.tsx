"use client";

import { useParams } from "next/navigation";
import { FileQuestion, Lock } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { DataLoadError } from "@/components/ui/data-load-error";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusBadge } from "@/components/ui/status-badge";
import {
  evidenceDisplayTitle,
  evidenceMediaPath,
  resolveEvidenceMediaKind,
  useEvidence,
  type EvidenceAttachment,
  type EvidenceDetail,
} from "@/lib/api/evidence";

export default function EvidencePlayerPage() {
  const params = useParams<{ id: string }>();
  const id = typeof params?.id === "string" ? params.id : "";
  const { data, error, isLoading, mutate } = useEvidence(id || null);

  if (error?.status === 401) {
    return (
      <EmptyState
        icon={Lock}
        title="Sign in required"
        description="You need to be signed in to view this evidence."
        data-testid="evidence-unauthorized"
      />
    );
  }

  if (error?.status === 404) {
    return (
      <EmptyState
        icon={FileQuestion}
        title="Evidence not found"
        description="This clip may have been deleted, or the link is wrong."
        data-testid="evidence-not-found"
      />
    );
  }

  if (error) {
    return (
      <DataLoadError
        what="this evidence"
        detail={error.message}
        onRetry={() => {
          void mutate();
        }}
      />
    );
  }

  if (isLoading || !data) {
    return (
      <div
        className="mx-auto flex w-full max-w-4xl flex-col gap-4"
        data-testid="evidence-loading"
      >
        <Skeleton className="h-8 w-56" />
        <Skeleton className="aspect-video w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }

  return <EvidencePlayer evidence={data} />;
}

function EvidencePlayer({ evidence }: { evidence: EvidenceDetail }) {
  const title = evidenceDisplayTitle(evidence);
  const transcodeStatus =
    typeof evidence.transcode?.status === "string"
      ? evidence.transcode.status
      : null;
  const mediaSrc = evidenceMediaPath(evidence.id, transcodeStatus);
  const mediaKind = resolveEvidenceMediaKind({
    media_kind: mediaKindFromMetadata(evidence.metadata),
    kind: evidence.kind,
    content_type: evidence.content_type,
    filename: evidence.filename,
  });

  return (
    <div
      className="mx-auto flex w-full max-w-4xl flex-col gap-6"
      data-testid="evidence-player"
    >
      <header className="flex flex-col gap-3">
        <h1
          className="font-serif text-2xl font-medium text-balance"
          data-testid="evidence-title"
        >
          {title}
        </h1>
        <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
          <span data-testid="evidence-filename">{evidence.filename}</span>
          <Badge variant="outline" data-testid="evidence-kind">
            {evidence.kind}
          </Badge>
          {transcodeStatus ? (
            <StatusBadge
              status={transcodeStatus}
              data-testid="evidence-transcode"
            >
              Transcode {transcodeStatus}
            </StatusBadge>
          ) : null}
        </div>
      </header>

      <Card>
        <CardContent className="p-0">
          {mediaKind === "video" ? (
            <video
              key={mediaSrc}
              controls
              preload="metadata"
              src={mediaSrc}
              className="aspect-video w-full bg-muted"
              data-testid="evidence-video"
            >
              <track kind="captions" label="No captions" />
            </video>
          ) : mediaKind === "image" ? (
            // Proxy path is same-origin; next/image is not configured for it.
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={mediaSrc}
              alt={title}
              className="max-h-[70vh] w-full bg-muted object-contain"
              data-testid="evidence-image"
            />
          ) : (
            <p
              className="px-4 py-12 text-center text-sm text-muted-foreground"
              data-testid="evidence-unplayable"
            >
              This evidence is not an image or video.
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Attachments</CardTitle>
          <CardDescription>
            Linked pull requests, issues, and branches.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <AttachmentsList attachments={evidence.attachments} />
        </CardContent>
      </Card>
    </div>
  );
}

function AttachmentsList({
  attachments,
}: {
  attachments: EvidenceAttachment[];
}) {
  if (attachments.length === 0) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="evidence-attachments">
        No attachments.
      </p>
    );
  }

  return (
    <ul className="space-y-2" data-testid="evidence-attachments">
      {attachments.map((link) => (
        <li
          key={link.id}
          className="flex flex-wrap items-center gap-2 text-sm"
        >
          <Badge variant="muted">{link.kind}</Badge>
          <span>{formatAttachment(link)}</span>
        </li>
      ))}
    </ul>
  );
}

function formatAttachment(link: EvidenceAttachment): string {
  if (link.kind === "github_pr" && link.pr_number != null) {
    return `${link.repo}#${link.pr_number}`;
  }
  if (link.kind === "github_issue" && link.issue_number != null) {
    return `${link.repo}#${link.issue_number}`;
  }
  if (link.kind === "github_branch" && link.branch) {
    return `${link.repo}@${link.branch}`;
  }
  return link.repo || link.kind;
}

function mediaKindFromMetadata(
  metadata: Record<string, unknown>,
): string | null {
  const value = metadata.media_kind;
  return typeof value === "string" ? value : null;
}
