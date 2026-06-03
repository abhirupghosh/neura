import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { AutomationsFixture } from "./automations-fixture";

export const metadata: Metadata = {
  title: "Automations Fixture | Neura",
  description: "Deterministic automations fixture for visual verification.",
};

/**
 * Dev-only fixture mirroring the ``/automations`` list page against a
 * deterministic in-memory payload — no backend / proxy required. Used
 * as the Playwright screenshot target for project 014 / NEURA-614.
 *
 * Mirrors the brief-fixture and source-pill-fixture conventions in the
 * codebase (404 in production via NODE_ENV check).
 */
export default function AutomationsFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }
  return <AutomationsFixture />;
}
