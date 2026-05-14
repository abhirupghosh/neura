"use client";

import * as React from "react";
import { Table as TableIcon } from "lucide-react";

import { TooltipProvider } from "@/components/ui/tooltip";
import { ComponentsTable } from "@/components/design-system/table/components-table";
import { SectionsTable } from "@/components/design-system/table/sections-table";
import { EmptyEntityTable } from "@/components/design-system/table/empty-entity-table";
import { EntityTabs } from "@/components/design-system/table/entity-tabs";
import { TokensFamilyBar } from "@/components/design-system/table/tokens-family-bar";
import { ToastProvider } from "@/components/design-system/table/toast";
import {
  useComponents,
  useSections,
  useFlows,
  usePages,
  useScreens,
  useSequences,
} from "@/components/design-system/table/hooks";
import type {
  EntityKind,
  TokenFamily,
} from "@/components/design-system/table/types";

export default function DesignSystemTablePage() {
  const components = useComponents();
  const sections = useSections();
  const screens = useScreens();
  const pages = usePages();
  const flows = useFlows();
  const sequences = useSequences();

  const [active, setActive] = React.useState<EntityKind>("components");
  const [tokenFamily, setTokenFamily] = React.useState<TokenFamily>("color");

  const counts: Record<EntityKind, number> = {
    components: components.total,
    sections: sections.total,
    screens: screens.total,
    pages: pages.total,
    flows: flows.total,
    tokens: 0,
    sequences: sequences.total,
  };

  return (
    <TooltipProvider>
      <ToastProvider>
        <div className="flex h-full flex-col gap-4">
          <header className="flex flex-col gap-1">
            <div className="flex items-center gap-2 text-xs uppercase tracking-wide text-muted-foreground">
              <TableIcon className="size-3.5" aria-hidden />
              <span>Lens 7 · Table</span>
            </div>
            <h1 className="text-2xl font-semibold">Table</h1>
            <p className="max-w-2xl text-sm text-muted-foreground">
              The power-user grid. Show me all the rows — let me sort, filter,
              and reach the schema doc at the cell level. Read-only in v1.
            </p>
          </header>

          <EntityTabs
            active={active}
            onChange={setActive}
            counts={counts}
          />

          <section
            id={`panel-${active}`}
            role="tabpanel"
            aria-labelledby={`entity-tab-${active}`}
            className="flex min-h-0 flex-1 flex-col gap-3"
          >
            {active === "components" ? (
              <ComponentsTable data={components.data} />
            ) : null}

            {active === "sections" ? (
              <SectionsTable data={sections.data} />
            ) : null}

            {active === "screens" ? (
              <EmptyEntityTable entity="screens" />
            ) : null}

            {active === "pages" ? <EmptyEntityTable entity="pages" /> : null}

            {active === "flows" ? <EmptyEntityTable entity="flows" /> : null}

            {active === "sequences" ? (
              <EmptyEntityTable entity="sequences" />
            ) : null}

            {active === "tokens" ? (
              <div className="flex flex-col gap-3">
                <TokensFamilyBar
                  active={tokenFamily}
                  onChange={setTokenFamily}
                  counts={{}}
                />
                <EmptyEntityTable
                  entity="tokens"
                  hint={
                    <>
                      The <code className="font-mono">{tokenFamily}</code>{" "}
                      family has no tokens yet.
                    </>
                  }
                />
              </div>
            ) : null}
          </section>
        </div>
      </ToastProvider>
    </TooltipProvider>
  );
}
