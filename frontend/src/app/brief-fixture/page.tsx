import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { BriefFixture } from "./brief-fixture";

export const metadata: Metadata = {
  title: "Brief Fixture | Neura",
  description: "Deterministic brief rendering fixture for visual verification.",
};

export default function BriefFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  return <BriefFixture />;
}
