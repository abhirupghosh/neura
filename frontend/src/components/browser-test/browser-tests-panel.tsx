"use client";

import useSWR from "swr";
import { Monitor } from "lucide-react";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  listBrowserTests,
  listBrowserTestRuns,
  listCredentials,
} from "@/lib/api";
import type {
  BrowserTest,
  BrowserTestRun,
  BrowserTestCredential,
} from "@/lib/types";
import { TestCard } from "./test-card";
import { CreateTestDialog } from "./create-test-dialog";
import { CredentialManager } from "./credential-manager";

export function BrowserTestsPanel() {
  const {
    data: tests,
    mutate: mutateTests,
  } = useSWR<BrowserTest[]>("browser-tests", () => listBrowserTests());

  const { data: credentials, mutate: mutateCredentials } = useSWR<
    BrowserTestCredential[]
  >("browser-test-credentials", () => listCredentials());

  // Fetch runs for all tests
  const { data: allRuns, mutate: mutateRuns } = useSWR<
    Record<string, BrowserTestRun[]>
  >(
    tests ? `browser-test-runs:${tests.map((t) => t.id).join(",")}` : null,
    async () => {
      if (!tests) return {};
      const entries = await Promise.all(
        tests.map(async (t) => {
          const runs = await listBrowserTestRuns(t.id);
          return [t.id, runs] as const;
        })
      );
      return Object.fromEntries(entries);
    }
  );

  function handleRefresh() {
    mutateTests();
    mutateRuns();
    mutateCredentials();
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between pb-4">
        <div>
          <h2 className="text-lg font-semibold">Browser Tests</h2>
          <p className="text-sm text-muted-foreground">
            Define and run headless UI tests with video recording
          </p>
        </div>
        <div className="flex gap-2">
          <CredentialManager
            credentials={credentials || []}
            onRefresh={handleRefresh}
          />
          <CreateTestDialog
            credentials={credentials || []}
            onCreated={handleRefresh}
          />
        </div>
      </div>

      {!tests ? (
        <div className="py-12 text-center text-muted-foreground">
          Loading tests...
        </div>
      ) : tests.length === 0 ? (
        <div className="py-12 text-center text-muted-foreground">
          <Monitor className="mx-auto mb-3 h-10 w-10 opacity-40" />
          <p>No browser tests yet</p>
          <p className="text-xs mt-1">
            Create your first test to get started
          </p>
        </div>
      ) : (
        <ScrollArea className="flex-1">
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {tests.map((test) => (
              <TestCard
                key={test.id}
                test={test}
                runs={allRuns?.[test.id] || []}
                onRefresh={handleRefresh}
              />
            ))}
          </div>
        </ScrollArea>
      )}
    </div>
  );
}
