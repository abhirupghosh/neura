"use client";

import { useParams, usePathname } from "next/navigation";

import { useTelemetrySession } from "@/lib/api/telemetry";

import { TelemetryGraphPage } from "../../_components/graph-page";

export default function SessionGraphPage() {
  const params = useParams<{ id: string }>();
  const pathname = usePathname() ?? "";
  const sessionId = params?.id;
  const { data: session } = useTelemetrySession(sessionId);
  const isAgent = pathname.includes("/agents/");
  const backHref = isAgent
    ? `/transcripts/agents/${sessionId}`
    : `/transcripts/${sessionId}`;
  const label = session?.nick || session?.repo_name || sessionId || "session";
  return (
    <TelemetryGraphPage
      backHref={backHref}
      backLabel="Back to transcript"
      title={`Graph · ${label}`}
      subtitle="Twin reconstruction of files this session walked. Drag to orbit, scroll to zoom."
      sessionId={sessionId}
    />
  );
}
