"use client";

import { BookOpen } from "lucide-react";

import { IntegrationSection } from "@/components/projects/integration-section";

// STUB — owned by Notion agent (PR #3); will be replaced at integration.
//
// This placeholder exists only so the project-settings redesign (PR #2)
// builds and typechecks against a stable import path + props contract. It
// intentionally contains NO real Notion logic (no add/remove/list, no API
// calls). The Notion agent replaces this file with the full multi-binding
// Notion workspace management UI.
//
// CONTRACT the Notion agent must honor:
//   export function NotionIntegrationSection(props: { projectId: string }): JSX.Element
//
// The parent (ProjectSettings) renders <NotionIntegrationSection projectId={...} />
// inside the integrations stack and passes nothing else. If the real component
// needs the current bindings or a refresh callback, extend the props here and
// update the call site in src/components/linear/project-settings.tsx — keep
// `projectId: string` as the first/required prop.

export interface NotionIntegrationSectionProps {
  projectId: string;
}

export function NotionIntegrationSection({
  projectId,
}: NotionIntegrationSectionProps) {
  // `projectId` is part of the contract the Notion agent (PR #3) will consume;
  // the stub keeps it data-attributed rather than dropping it on the floor.
  return (
    <IntegrationSection
      icon={BookOpen}
      title="Notion workspaces"
      description="Coming soon — managed by the Notion integration work."
      count={0}
      emptyLabel={
        <span data-project-id={projectId}>
          Notion workspace management is not available yet.
        </span>
      }
    />
  );
}
