"use client";

import { useParams } from "next/navigation";
import { DeploymentPipeline } from "@/components/pipeline/deployment-pipeline";

export default function PipelinePage() {
  const { projectId } = useParams<{ projectId: string }>();
  return <DeploymentPipeline key={projectId} projectId={projectId} />;
}
