import { Suspense } from "react";

import { ReviewPrView } from "@/components/reviews/review-pr-view";

export default function ReviewPrPage() {
  return (
    <Suspense>
      <ReviewPrView />
    </Suspense>
  );
}
