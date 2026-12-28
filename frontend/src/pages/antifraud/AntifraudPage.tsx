import { ChevronLeft, ChevronRight, Filter, RefreshCw, ShieldAlert } from "lucide-react";
import { Activity, useCallback, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";

import { ANTIFRAUD_PAGE_SIZE, listAntifraudIncidents } from "@entities/antifraud/api";
import type { AntifraudStatus } from "@entities/antifraud/api";
import { usePermissions } from "@entities/user/use-current-user";
import { allValues } from "@shared/lib/all-values";
import { formatDateTime } from "@shared/lib/relative-time";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { Button } from "@shared/ui/Button";
import { PillTabs } from "@shared/ui/PillTabs";
import { ListRow } from "@shared/ui/ListRow";
import { SelectDropdown } from "@shared/ui/SelectDropdown";
import { Spinner } from "@shared/ui/Spinner";
import { PAGE_CLASS, PAGE_SCROLL_CLASS } from "@shared/ui/classes";
import { EmptyState, ErrorState } from "@shared/ui/glass/EmptyState";

import { TrialDevicesCard } from "@pages/blacklist/TrialDevicesCard";
import { AntifraudIncidentDialog, IncidentStatus } from "./AntifraudIncidentDialog";
import { GuardPanel } from "./GuardPanel";
import { NetworkMonitor } from "./NetworkMonitor";
import { AntifraudScanButton } from "./AntifraudScanButton";
import { AntifraudSettingsCard } from "./AntifraudSettingsCard";

const STATUSES = allValues<AntifraudStatus>()(["OPEN", "HISTORICAL", "PENDING", "CONFIRMED", "DISMISSED"]);

export function AntifraudPage() {
  const { t } = useTranslation();
  const permissions = usePermissions();
  const unifiedScan = permissions.includes("ANTIFRAUD_VIEW") && permissions.includes("ANTIFRAUD_SCAN_START") && permissions.includes("ANTIFRAUD_SCAN_STATUS_VIEW");
  const [deviceRevision, setDeviceRevision] = useState(0);
  const refreshDevices = useCallback(() => setDeviceRevision((v) => v + 1), []);
  const [revision, setRevision] = useState(0);

  const [params, setParams] = useSearchParams();
  const view = permissions.includes("ANTIFRAUD_VIEW");
  const network = view && permissions.includes("ANTIFRAUD_DETAIL_VIEW");
  const settings = permissions.includes("ANTIFRAUD_SETTINGS_VIEW");
  const tabs = [
    { key: "incidents", label: t("antifraud.incidents"), visible: view },
    { key: "devices", label: t("blacklist.devices.title"), visible: permissions.includes("TRIAL_DEVICES_VIEW") },
    { key: "settings", label: `HWID · ${t("sidebar.settings")}`, visible: settings },
    { key: "network", label: t("antifraud.network.title"), visible: network },
    { key: "guard", label: "Fail2ban", visible: network && settings && permissions.includes("ANTIFRAUD_SETTINGS_MANAGE") },
  ].filter((tab) => tab.visible);
  const requested = params.has("incident") ? "incidents" : params.get("tab");
  const active = tabs.find((tab) => tab.key === requested)?.key ?? tabs[0]?.key;
  const select = (key: string) => {
    const next = new URLSearchParams(params);
    next.delete("incident");
    next.set("tab", key);
    setParams(next);
  };

  return (
    <div data-fills-main data-under-header className={PAGE_CLASS}>
      <div className={`${PAGE_SCROLL_CLASS} flex flex-col gap-4`}>
        <h1 className="text-xl font-semibold text-foreground">{t("sidebar.antifraud")}</h1>
        {active && tabs.length > 1 && (
          <div className="min-w-0 shrink-0">
            <PillTabs items={tabs} activeKey={active} onSelect={select} />
          </div>
        )}
        {active === "network" && <NetworkMonitor canReview={permissions.includes("ANTIFRAUD_REVIEW")} />}
        {active === "guard" && <GuardPanel edit={permissions.includes("ANTIFRAUD_ENFORCE")} />}
        {settings && (
          <Activity mode={active === "settings" ? "visible" : "hidden"}>
            <AntifraudSettingsCard canEdit={permissions.includes("ANTIFRAUD_SETTINGS_MANAGE")} />
          </Activity>
        )}
        {active === "incidents" && (
          <IncidentList key={revision} refreshDevices={refreshDevices}
            canScan={unifiedScan}
            canOpen={permissions.includes("ANTIFRAUD_DETAIL_VIEW")}
            canReview={permissions.includes("ANTIFRAUD_REVIEW")}
            canEnforce={permissions.includes("ANTIFRAUD_ENFORCE")}
          />
        )}
        {active === "devices" && (
          <TrialDevicesCard key={deviceRevision}
            canScan={!unifiedScan && permissions.includes("TRIAL_DEVICES_SCAN") && permissions.includes("SUBSCRIPTIONS_DEVICES_VIEW")}
            canOpen={permissions.includes("USERS_DETAIL_VIEW")}
            canOpenSubscription={permissions.includes("SUBSCRIPTIONS_DETAIL_VIEW")}
            canPause={permissions.includes("TRIAL_DEVICES_BLOCK") && permissions.includes("SUBSCRIPTIONS_HOLD_PLACE")}
            canBlock={permissions.includes("TRIAL_DEVICES_BLOCK") && permissions.includes("USERS_BLOCK")}
            canDisable={permissions.includes("SUBSCRIPTIONS_STATUS_MANAGE")}
            canDelete={permissions.includes("SUBSCRIPTIONS_DELETE")}
            canEdit={permissions.includes("TRIAL_DEVICES_EXCEPTION") && permissions.includes("USERS_UNBLOCK") && permissions.includes("BLACKLIST_SETTINGS_UPDATE")}
            onChanged={() => setRevision((v) => v + 1)}
          />
        )}
      </div>
    </div>
  );
}

function IncidentList({ canScan, canOpen, canReview, canEnforce, refreshDevices }: {
  refreshDevices: () => void;
  canScan: boolean;
  canOpen: boolean;
  canReview: boolean;
  canEnforce: boolean;
}) {
  const { t, i18n } = useTranslation();
  const [status, setStatus] = useState<AntifraudStatus | "">("");
  const [page, setPage] = useState(1);
  const [params, setParams] = useSearchParams();
  const selected = Number(params.get("incident"));
  const setSelected = (id: number | null) => {
    const next = new URLSearchParams(params);
    if (id === null) next.delete("incident");
    else next.set("incident", String(id));
    setParams(next, { replace: true });
  };
  const [state, reload] = useAsyncResource(
    (signal) => listAntifraudIncidents(page, status, signal), { deps: [page, status] },
  );
  const onScanFinished = useCallback(() => {
    setPage(1);
    reload();
    refreshDevices();
  }, [reload, refreshDevices]);
  const total = state.kind === "ready" ? state.data.total : 0;

  return (
    <section className="glass-panel flex min-w-0 flex-col gap-3 rounded-3xl p-3 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="px-1 text-base font-semibold">{t("antifraud.incidents")}</h2>
        <div className="flex min-w-0 flex-wrap gap-2">
          <SelectDropdown
            value={status}
            icon={Filter}
            placeholder={t("antifraud.allStatuses")}
            options={[
              { value: "", label: t("antifraud.allStatuses") },
              ...STATUSES.map((value) => ({ value, label: t(`antifraud.status.${value}`) })),
            ]}
            onChange={(value) => {
              setStatus(STATUSES.find((item) => item === value) ?? "");
              setPage(1);
            }}
          />
          <Button variant="glass" icon={RefreshCw} onClick={reload}>{t("antifraud.refresh")}</Button>
        </div>
      </div>
      {canScan && <AntifraudScanButton onFinished={onScanFinished} />}
      {state.kind === "loading" && <Spinner size="card" />}
      {state.kind === "error" && <ErrorState text={t("common.loadError")} />}
      {state.kind === "ready" && state.data.items.length === 0 && <EmptyState text={t("antifraud.empty")} />}
      {state.kind === "ready" && state.data.items.map((incident) => (
        <ListRow
          key={incident.id}
          disabled={!canOpen}
          onClick={() => setSelected(incident.id)}
          className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 px-3 py-2.5 md:grid-cols-[minmax(0,1fr)_auto_170px_16px] md:gap-4"
        >
          <span className="flex min-w-0 items-center gap-2.5">
            <ShieldAlert className="size-4 shrink-0 text-muted-foreground" />
            <span className="min-w-0">
              <span className="block truncate text-sm font-medium">{t("antifraud.repeatedTrial")} #{incident.id}</span>
              <span className="block truncate text-xs text-muted-foreground">
                {t("antifraud.subscription")} {incident.subscription_id ?? t("common.none")}
              </span>
            </span>
          </span>
          <IncidentStatus status={incident.status} />
          <time dateTime={incident.created_at} className="col-span-2 pl-6 text-xs text-muted-foreground md:col-span-1 md:pl-0">
            {formatDateTime(incident.created_at, i18n.language)}
          </time>
          <ChevronRight className="hidden size-4 text-muted-foreground md:block" />
        </ListRow>
      ))}
      {(page > 1 || total > ANTIFRAUD_PAGE_SIZE) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button variant="glass" icon={ChevronLeft} disabled={page === 1} onClick={() => setPage(page - 1)}>
            {t("antifraud.previousPage")}
          </Button>
          <span className="text-xs text-muted-foreground">
            {t("antifraud.page", { page: page.toLocaleString(i18n.language) })}
          </span>
          <Button variant="glass" icon={ChevronRight} disabled={page * ANTIFRAUD_PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
            {t("antifraud.nextPage")}
          </Button>
        </div>
      )}
      {canOpen && Number.isSafeInteger(selected) && selected > 0 && (
        <AntifraudIncidentDialog
          key={selected}
          incidentId={selected}
          canReview={canReview}
          canEnforce={canEnforce}
          onUpdated={onScanFinished}
          onClose={() => setSelected(null)}
        />
      )}
    </section>
  );
}
