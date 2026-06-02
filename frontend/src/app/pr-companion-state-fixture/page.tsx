import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { PrCompanionStateFixture } from "./pr-companion-state-fixture";

export const metadata: Metadata = {
  title: "PR Companion State Fixture | Neura",
  description: "Deterministic PR companion state fixture for visual verification.",
};

export default function PrCompanionStateFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  return <PrCompanionStateFixture />;
}
