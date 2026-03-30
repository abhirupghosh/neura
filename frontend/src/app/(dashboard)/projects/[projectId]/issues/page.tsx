"use client";

import { useParams } from "next/navigation";
import { IssueList } from "@/components/linear/issue-list";

export default function IssuesPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return <IssueList projectId={projectId} />;
}
