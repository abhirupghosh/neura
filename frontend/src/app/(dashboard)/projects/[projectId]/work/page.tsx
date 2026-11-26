"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { GitHubIssueList } from "@/components/github/issue-list";
import { PRList } from "@/components/github/pr-list";
import { Button } from "@/components/ui/button";

/**
 * Unified Work tab — issues + PRs in one surface. Deep-link routes
 * (`/issues`, `/prs`) remain for focused views.
 */
export default function WorkPage() {
  const params = useParams();
  const projectId = params.projectId as string;
  const base = `/projects/${projectId}`;

  return (
    <div className="space-y-8 p-4 md:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-heading text-h3 text-text-primary">Work</h1>
          <p className="mt-1 text-body-sm text-text-secondary">
            Issues and pull requests from repos linked to this project.
          </p>
        </div>
        <div className="flex gap-2">
          <Button asChild variant="outline" size="sm">
            <Link href={`${base}/issues`}>Issues only</Link>
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link href={`${base}/prs`}>PRs only</Link>
          </Button>
        </div>
      </div>

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-body font-medium text-text-primary">Issues</h2>
          <Button asChild variant="link" size="sm" className="h-auto -mx-4">
            <Link href={`${base}/issues`}>View all</Link>
          </Button>
        </div>
        <GitHubIssueList projectId={projectId} />
      </section>

      <section className="space-y-3 border-t border-border-default pt-8">
        <div className="flex items-center justify-between">
          <h2 className="text-body font-medium text-text-primary">
            Pull requests
          </h2>
          <Button asChild variant="link" size="sm" className="h-auto -mx-4">
            <Link href={`${base}/prs`}>View all</Link>
          </Button>
        </div>
        <PRList projectId={projectId} />
      </section>
    </div>
  );
}
