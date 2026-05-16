/**
 * Right-rail tab panel: Prose / Tokens / Relationships / Revisions /
 * Prototypes. Owns the active-tab state so deep links can preselect
 * a tab via the `?tab=` query param.
 */
"use client";

import { useCallback, useState } from "react";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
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
    <div className="flex h-full min-h-0 flex-col rounded-lg border bg-card">
      <Tabs
        value={tab}
        onValueChange={handleChange}
        className="flex h-full min-h-0 flex-col"
      >
        <div className="border-b px-3 pt-2">
          <TabsList variant="line" className="flex w-full justify-start gap-1">
            <TabsTrigger value="prose" data-testid="tab-prose">
              Prose
            </TabsTrigger>
            <TabsTrigger value="tokens" data-testid="tab-tokens">
              Tokens
            </TabsTrigger>
            <TabsTrigger value="code" data-testid="tab-code">
              Code
            </TabsTrigger>
            <TabsTrigger value="shotgun" data-testid="tab-shotgun">
              Shotgun
            </TabsTrigger>
            <TabsTrigger value="relationships" data-testid="tab-relationships">
              Refs
            </TabsTrigger>
            <TabsTrigger value="revisions" data-testid="tab-revisions">
              Revisions
            </TabsTrigger>
            <TabsTrigger value="prototypes" data-testid="tab-prototypes">
              Prototypes
              {prototypes && prototypes.length > 0 ? (
                <span className="ml-1 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                  {prototypes.length}
                </span>
              ) : null}
            </TabsTrigger>
          </TabsList>
        </div>

        <div className="flex-1 overflow-y-auto p-3">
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
