/**
 * Right-rail tab panel: Prose / Tokens / Relationships / Revisions /
 * Prototypes. Owns the active-tab state so deep links can preselect
 * a tab via the `?tab=` query param.
 */
"use client";

import { useCallback, useState } from "react";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import type { DSComponent, Prototype } from "@/lib/design-system/types";
import { CodeTab } from "./code-tab";
import { ProseTab } from "./prose-tab";
import { TokensTab } from "./tokens-tab";
import { RelationshipsTabEdit } from "./relationships/relationships-tab-edit";
import { RevisionsTab } from "./revisions-tab";
import { PrototypesTab } from "./prototypes-tab";
import { ShotgunTab } from "./shotgun/shotgun-tab";

type TabKey =
  | "prose"
  | "tokens"
  | "code"
  | "shotgun"
  | "relationships"
  | "revisions"
  | "prototypes";

const TAB_KEYS: ReadonlyArray<TabKey> = [
  "prose",
  "tokens",
  "code",
  "shotgun",
  "relationships",
  "revisions",
  "prototypes",
];

interface DetailTabsProps {
  component: DSComponent;
  prototypes: Prototype[] | undefined;
  defaultTab?: TabKey;
}

export function DetailTabs({
  component,
  prototypes,
  defaultTab = "prose",
}: DetailTabsProps) {
  // `defaultTab` doubles as the initial tab from the URL and as a remount
  // key — when the URL changes we get a fresh instance with the new initial
  // value instead of mutating state inside an effect.
  const initial: TabKey = TAB_KEYS.includes(defaultTab) ? defaultTab : "prose";
  const [tab, setTab] = useState<TabKey>(initial);

  // Mirror tab → URL inside the change handler so we never call setState
  // from an effect (lint rule `react-hooks/set-state-in-effect`).
  const handleChange = useCallback((next: string) => {
    const value = (TAB_KEYS as readonly string[]).includes(next)
      ? (next as TabKey)
      : "prose";
    setTab(value);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (value && value !== "prose") url.searchParams.set("tab", value);
      else url.searchParams.delete("tab");
      window.history.replaceState({}, "", url.toString());
    }
  }, []);

  return (
    /*
     * NEURA-535: ``min-w-0`` on the root + the Tabs surface so the tab
     * panel can shrink below the natural ``min-content`` width of its
     * children (CodeMirror, the shotgun variant grid). Without it, the
     * 360px right rail of the Inspector overflows horizontally and
     * cascades out to the page body — pushing the entire layout off
     * the left edge of the viewport.
     */
    <div className="flex h-full min-h-0 min-w-0 flex-col rounded-lg border bg-card">
      <Tabs
        value={tab}
        onValueChange={handleChange}
        className="flex h-full min-h-0 min-w-0 flex-col"
      >
        {/*
         * NEURA-533 item 3: seven tabs overflow the 360px right rail
         * (live audit measured scrollWidth 544 in clientWidth 357).
         * Mitigations:
         *   1. Wrap the TabsList in a horizontal scroll container with
         *      leading + trailing fade gradients so the scroll affordance
         *      is obvious — clipped tabs are now visibly clipped, not
         *      silently lost off-screen.
         *   2. Shorten labels on narrow rails (`Prototypes` → `Protos`,
         *      `Revisions` → `Revs`) below `xl` so the seven fit when
         *      there's headroom.
         */}
        <div className="relative border-b px-3 pt-2">
          <TabsList
            variant="line"
            className={cn(
              "flex w-full justify-start gap-1",
              "overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
              "snap-x snap-mandatory scroll-px-3",
            )}
            data-testid="inspector-detail-tabs-list"
          >
            <TabsTrigger value="prose" data-testid="tab-prose" className="snap-start">
              Prose
            </TabsTrigger>
            <TabsTrigger value="tokens" data-testid="tab-tokens" className="snap-start">
              Tokens
            </TabsTrigger>
            <TabsTrigger value="code" data-testid="tab-code" className="snap-start">
              Code
            </TabsTrigger>
            <TabsTrigger value="shotgun" data-testid="tab-shotgun" className="snap-start">
              Shotgun
            </TabsTrigger>
            <TabsTrigger
              value="relationships"
              data-testid="tab-relationships"
              className="snap-start"
            >
              Refs
            </TabsTrigger>
            <TabsTrigger
              value="revisions"
              data-testid="tab-revisions"
              className="snap-start"
            >
              <span className="xl:hidden">Revs</span>
              <span className="hidden xl:inline">Revisions</span>
            </TabsTrigger>
            <TabsTrigger
              value="prototypes"
              data-testid="tab-prototypes"
              className="snap-start"
            >
              <span className="xl:hidden">Protos</span>
              <span className="hidden xl:inline">Prototypes</span>
              {prototypes && prototypes.length > 0 ? (
                <span className="ml-1 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                  {prototypes.length}
                </span>
              ) : null}
            </TabsTrigger>
          </TabsList>
          {/* Fade gradients — purely decorative.
              ``pointer-events-none`` so they never intercept clicks. */}
          <div
            aria-hidden
            className="pointer-events-none absolute inset-y-0 left-0 w-6 bg-gradient-to-r from-card to-transparent"
          />
          <div
            aria-hidden
            className="pointer-events-none absolute inset-y-0 right-0 w-6 bg-gradient-to-l from-card to-transparent"
          />
        </div>

        {/*
         * NEURA-535: ``min-w-0 overflow-x-hidden`` on the tab body so any
         * single un-shrinkable tab (CodeMirror code lines, the shotgun
         * variant grid in the narrow rail) clips at the rail boundary
         * instead of blowing horizontal scroll out to the page body.
         * Individual tabs that need horizontal scrolling for their own
         * content (e.g. CodeMirror) own that affordance internally.
         */}
        <div className="min-w-0 flex-1 overflow-x-hidden overflow-y-auto p-3">
          <TabsContent value="prose">
            <ProseTab component={component} />
          </TabsContent>
          <TabsContent value="tokens">
            <TokensTab component={component} />
          </TabsContent>
          <TabsContent value="code">
            <CodeTab kind="component" slug={component.slug} />
          </TabsContent>
          <TabsContent value="shotgun">
            {/*
              The Inspector currently only mounts for components — when
              section/screen/page/flow Inspectors land, swap the literal
              for the appropriate kind. The ShotgunTab API already
              accepts the full BlockCodeKind union.
            */}
            <ShotgunTab kind="component" slug={component.slug} />
          </TabsContent>
          <TabsContent value="relationships">
            <RelationshipsTabEdit
              block={{ kind: "component", block: component }}
            />
          </TabsContent>
          <TabsContent value="revisions">
            <RevisionsTab component={component} />
          </TabsContent>
          <TabsContent value="prototypes">
            <PrototypesTab component={component} prototypes={prototypes} />
          </TabsContent>
        </div>
      </Tabs>
    </div>
  );
}
