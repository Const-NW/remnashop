import {
  CalendarClock,
  CalendarDays,
  CalendarX,
  Languages,
  Layers,
  Mail,
  Package,
  Send,
  UserPlus,
  Wallet,
  WifiOff,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useState } from "react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { AdLink } from "@entities/advertising/api";
import type { AudienceFilters, SubscriptionFilter } from "@entities/audience/api";
import { applyFilterChange } from "@entities/audience/exclusive";
import type { Plan } from "@entities/plans/api";
import type { Locale } from "@entities/translations/api";
import { allValues } from "@shared/lib/all-values";
import { formatDate } from "@shared/lib/relative-time";
import { ChoiceChip } from "@shared/ui/ChoiceChip";
import { DatePickerField } from "@shared/ui/DatePickerField";
import { Input } from "@shared/ui/glass/Input";
import { Row } from "@shared/ui/glass/Row";

const SUBSCRIPTIONS = allValues<SubscriptionFilter>()(["ACTIVE", "TRIAL", "EXPIRED", "LIMITED", "NONE"]);
const MAX_NOT_CONNECTED_DAYS = 30;
const DAY_PRESETS = [3, 7, 30, 90];

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

function withSaved(options: { id: number; name: string }[], ids: number[]): { id: number; name: string }[] {
  const missing = ids.filter((id) => !options.some((option) => option.id === id));
  return [...options, ...missing.map((id) => ({ id, name: `#${id}` }))];
}

interface AudienceFilterRowsProps<T extends AudienceFilters> {
  audience: T;
  onChange: (audience: T) => void;
  plans: Plan[];
  adLinks: AdLink[];
  botLocales: Locale[];
  disabled?: boolean;
}

/** One Row per customer filter, for a SectionRows. */
export function AudienceFilterRows<T extends AudienceFilters>({
  audience,
  onChange,
  plans,
  adLinks,
  botLocales,
  disabled = false,
}: AudienceFilterRowsProps<T>) {
  const { t, i18n } = useTranslation();
  const set = (patch: Partial<AudienceFilters>) => onChange(applyFilterChange(audience, patch));
  const chip = (key: string | number, active: boolean, label: string, onClick: () => void) => (
    <ChoiceChip key={key} active={active} disabled={disabled} onClick={onClick}>
      {label}
    </ChoiceChip>
  );
  const dayChips = (value: number | null, apply: (days: number | null) => void) => [
    chip("any", value === null, t("broadcasts.editor.audience.any"), () => apply(null)),
    ...DAY_PRESETS.map((days) =>
      chip(days, value === days, t("broadcasts.editor.audience.withinDays", { count: days }), () => apply(days)),
    ),
  ];
  const triState = (id: string, value: boolean | null, apply: (next: boolean | null) => void) => [
    chip(`${id}-any`, value === null, t("broadcasts.editor.audience.any"), () => apply(null)),
    chip(`${id}-yes`, value === true, t("common.yes"), () => apply(true)),
    chip(`${id}-no`, value === false, t("common.no"), () => apply(false)),
  ];
  const oneDateOnly = (audience.registered_from === null) !== (audience.registered_to === null);
  // a saved value the shop no longer lists (or this admin can't) still shows, to be cleared
  const planOptions = withSaved(plans, audience.plan_ids);
  const adLinkOptions = withSaved(adLinks, audience.ad_link_ids);
  const localeOptions = [...new Set([...botLocales, ...audience.locales])];
  const [openKey, setOpenKey] = useState<string | null>(null);

  const any = t("broadcasts.editor.audience.any");
  const listSummary = (labels: string[]) => (labels.length ? labels.join(", ") : any);
  const daysSummary = (value: number | null) =>
    value === null ? any : t("broadcasts.editor.audience.withinDays", { count: value });
  const triSummary = (value: boolean | null) => (value === null ? any : value ? t("common.yes") : t("common.no"));
  const date = (iso: string | null) => (iso ? formatDate(iso, i18n.language) : "…");

  // one row per filter: its choice under the label, its controls folded out under it, one open at a time
  const filters: { key: string; icon: LucideIcon; label: string; summary: string; panel: ReactNode }[] = [
    {
      key: "subscription",
      icon: Layers,
      label: t("broadcasts.editor.audience.subscription"),
      summary: listSummary(audience.subscription.map((s) => t(`broadcasts.editor.audience.subscriptionChip.${s}`))),
      panel: SUBSCRIPTIONS.map((s) =>
        chip(s, audience.subscription.includes(s), t(`broadcasts.editor.audience.subscriptionChip.${s}`), () =>
          set({ subscription: toggle(audience.subscription, s) }),
        ),
      ),
    },
    ...(planOptions.length > 0
      ? [
          {
            key: "plans",
            icon: Package,
            label: t("broadcasts.editor.audience.plans"),
            summary: listSummary(planOptions.filter((plan) => audience.plan_ids.includes(plan.id)).map((plan) => plan.name)),
            panel: [
              chip("all", audience.plan_ids.length === 0, t("broadcasts.editor.audience.all"), () => set({ plan_ids: [] })),
              ...planOptions.map((plan) =>
                chip(plan.id, audience.plan_ids.includes(plan.id), plan.name, () =>
                  set({ plan_ids: toggle(audience.plan_ids, plan.id) }),
                ),
              ),
            ],
          },
        ]
      : []),
    {
      key: "expires",
      icon: CalendarClock,
      label: t("broadcasts.editor.audience.expires"),
      summary: daysSummary(audience.expires_within_days),
      panel: [
        ...dayChips(audience.expires_within_days, (days) => set({ expires_within_days: days })),
        <p key="hint" className="w-full text-xs text-muted-foreground">
          {t("broadcasts.editor.audience.expiresTrialHint")}
        </p>,
      ],
    },
    {
      key: "expired",
      icon: CalendarX,
      label: t("broadcasts.editor.audience.expired"),
      summary: daysSummary(audience.expired_within_days),
      panel: dayChips(audience.expired_within_days, (days) => set({ expired_within_days: days })),
    },
    {
      key: "notConnected",
      icon: WifiOff,
      label: t("broadcasts.editor.audience.notConnected"),
      summary: daysSummary(audience.not_connected_within_days),
      panel: (
        <div className="w-28">
          <Input
            type="number"
            min={1}
            max={MAX_NOT_CONNECTED_DAYS}
            inputMode="numeric"
            disabled={disabled}
            value={audience.not_connected_within_days ?? ""}
            placeholder={any}
            // no "(days)" in the label: the unit sits in the field
            suffix={t("broadcasts.editor.audience.daysSuffix")}
            onChange={(event) => {
              const days = Math.trunc(Number(event.target.value));
              set({
                not_connected_within_days:
                  event.target.value === "" || !Number.isFinite(days)
                    ? null
                    : Math.min(Math.max(days, 1), MAX_NOT_CONNECTED_DAYS),
              });
            }}
          />
        </div>
      ),
    },
    {
      key: "paid",
      icon: Wallet,
      label: t("broadcasts.editor.audience.paid"),
      summary: triSummary(audience.paid),
      panel: triState("paid", audience.paid, (paid) => set({ paid })),
    },
    {
      key: "telegram",
      icon: Send,
      label: t("broadcasts.editor.audience.hasTelegram"),
      summary: triSummary(audience.has_telegram),
      panel: triState("telegram", audience.has_telegram, (has_telegram) => set({ has_telegram })),
    },
    {
      key: "email",
      icon: Mail,
      label: t("broadcasts.editor.audience.hasEmail"),
      summary: triSummary(audience.has_email),
      panel: triState("email", audience.has_email, (has_email) => set({ has_email })),
    },
    ...(botLocales.length > 1 || audience.locales.length > 0
      ? [
          {
            key: "language",
            icon: Languages,
            label: t("broadcasts.editor.audience.language"),
            summary: listSummary(audience.locales.map((locale) => locale.toUpperCase())),
            panel: [
              chip("all", audience.locales.length === 0, t("broadcasts.editor.audience.all"), () => set({ locales: [] })),
              ...localeOptions.map((locale) =>
                chip(locale, audience.locales.includes(locale), locale.toUpperCase(), () =>
                  set({ locales: toggle(audience.locales, locale) }),
                ),
              ),
            ],
          },
        ]
      : []),
    {
      key: "source",
      icon: UserPlus,
      label: t("broadcasts.editor.audience.source"),
      summary: listSummary([
        ...(audience.referred ? [t("broadcasts.editor.audience.referred")] : []),
        ...adLinkOptions.filter((link) => audience.ad_link_ids.includes(link.id)).map((link) => link.name),
      ]),
      panel: [
        chip(
          "any",
          audience.referred === null && audience.ad_link_ids.length === 0,
          t("broadcasts.editor.audience.anySource"),
          () => set({ referred: null, ad_link_ids: [] }),
        ),
        chip("referred", audience.referred === true, t("broadcasts.editor.audience.referred"), () =>
          set({ referred: audience.referred === true ? null : true }),
        ),
        ...adLinkOptions.map((link) =>
          chip(link.id, audience.ad_link_ids.includes(link.id), t("broadcasts.editor.audience.adLink", { name: link.name }), () =>
            set({ ad_link_ids: toggle(audience.ad_link_ids, link.id) }),
          ),
        ),
      ],
    },
    {
      key: "registered",
      icon: CalendarDays,
      label: t("broadcasts.editor.audience.registered"),
      summary:
        audience.registered_from || audience.registered_to
          ? `${date(audience.registered_from)} – ${date(audience.registered_to)}`
          : any,
      panel: disabled ? null : (
        <div className="flex w-full flex-col gap-1">
          <div className="grid grid-cols-2 gap-2">
            <DatePickerField
              value={audience.registered_from ?? ""}
              placeholder={t("broadcasts.editor.audience.from")}
              onChange={(value) => set({ registered_from: value || null })}
            />
            <DatePickerField
              value={audience.registered_to ?? ""}
              placeholder={t("broadcasts.editor.audience.to")}
              onChange={(value) => set({ registered_to: value || null })}
            />
          </div>
          {oneDateOnly && <span className="text-xs text-error">{t("broadcasts.editor.audience.bothDates")}</span>}
        </div>
      ),
    },
  ];

  return (
    <>
      {filters.map((filter) => (
        <Row
          key={filter.key}
          icon={filter.icon}
          label={filter.label}
          description={filter.summary}
          expanded={openKey === filter.key}
          onClick={() => setOpenKey(openKey === filter.key ? null : filter.key)}
          panel={filter.panel && <div className="flex flex-wrap gap-1.5">{filter.panel}</div>}
        />
      ))}
    </>
  );
}
