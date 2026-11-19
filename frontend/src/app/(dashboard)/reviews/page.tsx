import { Suspense } from "react";

import { ReviewsInbox } from "@/components/reviews/reviews-inbox";

export default function ReviewsPage() {
  return (
    <Suspense>
      <ReviewsInbox />
    </Suspense>
  );
}
