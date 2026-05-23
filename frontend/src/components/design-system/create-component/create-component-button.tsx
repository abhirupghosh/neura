"use client";

/**
 * Primary CTA that mounts ``CreateComponentWizard`` on click. Lives
 * in the catalog header — gives users a one-click entrypoint to the
 * Phase 14 wizard without leaving the index they're already on.
 */

import { useState } from "react";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { InspectorToastProvider } from "@/components/design-system/inspector/toast";

import { CreateComponentWizard } from "./create-component-wizard";

export function CreateComponentButton({
  className,
}: {
  className?: string;
}) {
  const [open, setOpen] = useState(false);

  return (
    // Wrap in the toast provider so the wizard's success toast lands
    // somewhere visible when launched from the catalog (which doesn't
    // own its own provider).
    <InspectorToastProvider>
      <Button
        type="button"
        size="sm"
        onClick={() => setOpen(true)}
        className={className}
        data-testid="create-component-button"
      >
        <Plus className="mr-1.5 h-3.5 w-3.5" />
        Create component
      </Button>

      <CreateComponentWizard open={open} onOpenChange={setOpen} />
    </InspectorToastProvider>
  );
}
