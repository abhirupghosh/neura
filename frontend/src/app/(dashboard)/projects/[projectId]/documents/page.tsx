"use client";

import { useParams } from "next/navigation";
import { DocumentLibrary } from "@/components/document-library";

export default function ProjectDocumentsPage() {
  const params = useParams();
  return <DocumentLibrary projectId={params.projectId as string} />;
}
