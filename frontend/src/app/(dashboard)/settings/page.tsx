"use client";

import { OAuthSetupWizard } from "@/components/linear/oauth-setup-wizard";
import { ConnectButton } from "@/components/linear/connect-button";

export default function SettingsPage() {
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold">Settings</h1>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Linear Integration</h2>
        <div className="rounded-lg border p-6 space-y-6">
          <div>
            <h3 className="text-sm font-medium mb-2">OAuth Configuration (Admin)</h3>
            <p className="mb-3 text-sm text-muted-foreground">
              Configure the Linear OAuth app and webhook secret used by Neura.
            </p>
            <OAuthSetupWizard />
          </div>
          <div className="border-t pt-4">
            <h3 className="text-sm font-medium mb-2">Your Connection</h3>
            <ConnectButton />
          </div>
        </div>
      </section>
    </div>
  );
}
