import type { ApiSchema } from "@shared/api/schemas";

export type SubscriptionFilter = ApiSchema<"AudienceSubscriptionFilter">;

/** Customer filters shared by broadcasts and promocodes; all of them must hold. */
export type AudienceFilters = ApiSchema<"AudienceFiltersDto-Output">;

export const EMPTY_AUDIENCE_FILTERS: AudienceFilters = {
  subscription: [],
  plan_ids: [],
  expires_within_days: null,
  expired_within_days: null,
  not_connected_within_days: null,
  paid: null,
  locales: [],
  registered_from: null,
  registered_to: null,
  ad_link_ids: [],
  referred: null,
  has_telegram: null,
  has_email: null,
};
