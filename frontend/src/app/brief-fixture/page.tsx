import { notFound } from "next/navigation";

import { BriefFixture } from "./brief-fixture";

export default function BriefFixturePage() {
  if (process.env.NODE_ENV === "production") {
    notFound();
  }

  return <BriefFixture />;
}
