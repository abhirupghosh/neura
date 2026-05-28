"use client";

import { useParams } from "next/navigation";
import { PRList } from "@/components/github/pr-list";

export default function PRsPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return <PRList projectId={projectId} />;
}
