import type { ParseKeys, TFunction } from "i18next";

import type { AudienceFilters } from "@entities/audience/api";
import i18n from "@shared/i18n";
import { formatDate } from "@shared/lib/relative-time";

const toDate = (value: string | null) => (value ? value.slice(0, 10) : null);

/** The API returns a datetime; the date pickers work in "YYYY-MM-DD". */
export function withPickerDates<T extends AudienceFilters>(audience: T): T {
  return {
    ...audience,
    registered_from: toDate(audience.registered_from),
    registered_to: toDate(audience.registered_to),
  };
}

/** Each filter set, in words; empty for everyone. */
export function filterParts(
  a: AudienceFilters,
  t: TFunction,
  plans: { id: number; name: string }[],
): string[] {
  const parts: string[] = [];
  if (a.subscription.length) {
    // the editor's chip names
    const names = a.subscription.map((s) => t(`broadcasts.editor.audience.subscriptionChip.${s}` as ParseKeys));
    parts.push(t("broadcasts.audience.subscriptionList", { names: names.join(", ") }));
  }
  if (a.plan_ids.length) {
    const names = a.plan_ids.map((id) => plans.find((plan) => plan.id === id)?.name ?? `#${id}`);
    parts.push(t("broadcasts.audience.plans", { names: names.join(", ") }));
  }
  if (a.expires_within_days !== null) {
    parts.push(t("broadcasts.audience.expiresWithin", { days: a.expires_within_days }));
  }
  if (a.expired_within_days !== null) {
    parts.push(t("broadcasts.audience.expiredWithin", { days: a.expired_within_days }));
  }
  if (a.not_connected_within_days !== null) {
    parts.push(t("broadcasts.audience.notConnected", { days: a.not_connected_within_days }));
  }
  if (a.paid !== null) parts.push(t(a.paid ? "broadcasts.audience.paid" : "broadcasts.audience.notPaid"));
  if (a.has_telegram !== null) {
    parts.push(t(a.has_telegram ? "broadcasts.audience.withTelegram" : "broadcasts.audience.withoutTelegram"));
  }
  if (a.has_email !== null) {
    parts.push(t(a.has_email ? "broadcasts.audience.withEmail" : "broadcasts.audience.withoutEmail"));
  }
  if (a.locales.length) {
    parts.push(t("broadcasts.audience.locales", { locales: a.locales.map((l) => l.toUpperCase()).join(", ") }));
  }
  if (a.registered_from || a.registered_to) {
    parts.push(
      t("broadcasts.audience.registered", {
        from: a.registered_from ? formatDate(a.registered_from, i18n.language) : "…",
        to: a.registered_to ? formatDate(a.registered_to, i18n.language) : "…",
      }),
    );
  }
  if (a.ad_link_ids.length) parts.push(t("broadcasts.audience.adLinks", { count: a.ad_link_ids.length }));
  if (a.referred !== null) {
    parts.push(t(a.referred ? "broadcasts.audience.referred" : "broadcasts.audience.notReferred"));
  }
  return parts;
}
