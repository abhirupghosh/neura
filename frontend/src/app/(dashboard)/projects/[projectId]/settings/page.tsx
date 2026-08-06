"use client";

import { useParams } from "next/navigation";
import { ProjectSettings } from "@/components/projects/project-settings";

export default function ProjectSettingsPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return <ProjectSettings projectId={projectId} />;
}
