import { notFound } from "next/navigation";

import { PrCompanionStateFixture } from "./pr-companion-state-fixture";

export default function PrCompanionStateFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  return <PrCompanionStateFixture />;
}
