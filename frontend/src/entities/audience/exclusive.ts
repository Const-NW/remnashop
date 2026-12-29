import type { AudienceFilters, SubscriptionFilter } from "@entities/audience/api";

/** Applies a change and clears the filters it rules out. The status, plan and day filters all test
 * one subscription, so an active one and one that expired recently would match no one. */
export function applyFilterChange<T extends AudienceFilters>(audience: T, patch: Partial<AudienceFilters>): T {
  const next: T = { ...audience, ...patch };
  const without = (...statuses: SubscriptionFilter[]) => next.subscription.filter((s) => !statuses.includes(s));

  for (const status of patch.subscription ?? []) {
    if (audience.subscription.includes(status)) continue;
    if (status !== "EXPIRED") next.expired_within_days = null;
    if (status === "EXPIRED" || status === "NONE") {
      next.expires_within_days = null;
      next.not_connected_within_days = null;
    }
    if (status === "NONE") next.plan_ids = [];
  }
  if (patch.plan_ids?.length) next.subscription = without("NONE");
  if (patch.expires_within_days || patch.not_connected_within_days) {
    next.subscription = without("EXPIRED", "NONE");
    next.expired_within_days = null;
  }
  if (patch.expired_within_days) {
    next.subscription = without("ACTIVE", "TRIAL", "LIMITED", "NONE");
    next.expires_within_days = null;
    next.not_connected_within_days = null;
  }
  return next;
}
