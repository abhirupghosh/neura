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
import type { EntityKind } from "@/components/design-system/table/types";
import { MobileDesktopNotice } from "@/components/design-system/mobile-desktop-notice";
import { useIsMobile } from "@/hooks/use-is-mobile";
import {
  useComponents,
  useFlows,
  usePages,
  useScreens,
  useSections,
  useSequences,
  useTokensByFamily,
} from "@/lib/design-system/hooks";
import type { TokenFamily } from "@/lib/design-system/types";

export default function DesignSystemTablePage() {
  const isMobile = useIsMobile();
  if (isMobile) {
    return (
      <div className="flex h-full flex-col gap-4">
        <header className="flex flex-col gap-1">
          <div className="flex items-center gap-2 text-xs uppercase tracking-wide text-muted-foreground">
            <TableIcon className="size-3.5" aria-hidden />
            <span>Lens 7 · Table</span>
          </div>
          <h1 className="text-2xl font-semibold">Table</h1>
        </header>
        <MobileDesktopNotice
          lensLabel="Table"
          reason="The power-user grid expects sortable, filterable columns that need a wider canvas than a phone. Browse the design-system as cards in the Catalog grid instead."
          alternativeHref="/design-system/catalog"
          alternativeLabel="Open the Catalog grid"
          icon={TableIcon}
          testId="table-mobile-placeholder"
        />
      </div>
    );
  }
  return <DesignSystemTablePageDesktop />;
}

function DesignSystemTablePageDesktop() {
  // Foundation SWR hooks. Each returns `{ data, isLoading, error }` where
  // `data` is `undefined` while loading; we coerce to an empty list and
  // derive counts/lengths from that.
  const components = useComponents();
  const sections = useSections();
  const screens = useScreens();
  const pages = usePages();
  const flows = useFlows();
  const sequences = useSequences();

  const [active, setActive] = React.useState<EntityKind>("components");
  const [tokenFamily, setTokenFamily] = React.useState<TokenFamily>("color");
  const tokensInFamily = useTokensByFamily(tokenFamily);

  const componentsData = components.data ?? [];
  const sectionsData = sections.data ?? [];
  const screensData = screens.data ?? [];
  const pagesData = pages.data ?? [];
  const flowsData = flows.data ?? [];
  const sequencesData = sequences.data ?? [];
  const tokensData = tokensInFamily.data ?? [];

  const counts: Record<EntityKind, number> = {
    components: componentsData.length,
    sections: sectionsData.length,
    screens: screensData.length,
    pages: pagesData.length,
    flows: flowsData.length,
    tokens: tokensData.length,
    sequences: sequencesData.length,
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
              <ComponentsTable data={componentsData} />
            ) : null}

            {active === "sections" ? (
              <SectionsTable data={sectionsData} />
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
                  counts={{ [tokenFamily]: tokensData.length }}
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
