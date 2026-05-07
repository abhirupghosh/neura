"use client";

import { useParams } from "next/navigation";
import { ArtifactLibrary } from "@/components/artifact-library";

export default function ProjectLibraryPage() {
  const params = useParams();
  return <ArtifactLibrary scope="project" projectId={params.projectId as string} />;
}
