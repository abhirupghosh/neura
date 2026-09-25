import type { UserScope } from "@/lib/api/productivity";

import type { ProductivityContext } from "../productivity-shell";

/** Is this scope the caller alone? (`self`, or an explicit list of just them.) */
export function isSelfScope(scope: UserScope, ownUserId: string | undefined): boolean {
  if (scope.kind === "self") return true;
  if (scope.kind === "all") return false;
  return scope.ids.length === 1 && scope.ids[0] === ownUserId;
}

/** The page-context props every `InsightPanel` takes. */
export function insightProps(ctx: ProductivityContext) {
  return {
    scope: ctx.filters.people,
    window: ctx.window,
    ready: ctx.ready,
    searchParams: ctx.searchParams,
    isSelf: isSelfScope(ctx.filters.people, ctx.ownUserId),
    hrefQuery: ctx.sharedQuery,
  };
}
