import { ScanSearch, Fingerprint, User, ChevronLeft, ChevronRight } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { scanTrialDevices, blockTrialDevice, type TrialDeviceAction, listTrialDevices, setTrialDeviceException, type TrialDeviceUser } from "@entities/blacklist/api";
import { getErrorMessage } from "@shared/api/http";
import { useOpenEntity } from "@shared/lib/entity-dialogs";
import { toast } from "@shared/lib/toast";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { useDebouncedValue } from "@shared/lib/use-debounced-value";
import { Button } from "@shared/ui/Button";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { EmptyState, ErrorState } from "@shared/ui/glass/EmptyState";
import { Row } from "@shared/ui/glass/Row";
import { SectionFields, SectionRows } from "@shared/ui/glass/Section";
import { PillTabs } from "@shared/ui/PillTabs";
import { SearchField } from "@shared/ui/SearchField";
import { Spinner } from "@shared/ui/Spinner";

import { BlacklistCard } from "./BlacklistCard";

interface TrialDevicesCardProps {
  canScan: boolean;
  canOpen: boolean;
  canEdit: boolean;
  canOpenSubscription: boolean;
  canPause: boolean;
  canBlock: boolean;
  canDisable: boolean;
  canDelete: boolean;
  onChanged: () => void;
}

type Tab = "pending" | "blocked" | "allowed";

export function TrialDevicesCard({ canScan, canOpen, canEdit, canOpenSubscription, canPause, canBlock, canDisable, canDelete, onChanged }: TrialDevicesCardProps) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<Tab>("pending");
  const exempt = tab === "allowed";
  const pending = tab === "pending";
  const [blockTarget, setBlockTarget] = useState<TrialDeviceUser | null>(null);
  const [policy, setPolicy] = useState<TrialDeviceAction>("NONE");
  const choices: Exclude<TrialDeviceAction, "PAUSE">[] = ["NONE"];
  if (canDisable) choices.push("DISABLE");
  if (canDelete) choices.push("DELETE");
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const query = useDebouncedValue(search.trim(), 200);
  const [target, setTarget] = useState<TrialDeviceUser | null>(null);
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<Awaited<ReturnType<typeof scanTrialDevices>> | null>(null);
  const [saving, setSaving] = useState(false);
  const [state, reload] = useAsyncResource(
    (signal) => listTrialDevices(exempt, pending, page, query, signal),
    { deps: [tab, page, query], onSuccess: (result) => {
      if (!result.items.length && page > 1) setPage(1);
    } },
  );
  const data = state.kind === "ready" ? state.data : null;
  const action = t(exempt ? "blacklist.devices.restore" : "blacklist.devices.allow");

  const { openUser, openSubscription } = useOpenEntity();
  const account = (id: number, label: string) => canOpen ? (
    <button
      type="button"
      className="cursor-pointer break-all text-left font-semibold text-primary hover:underline"
      onClick={() => openUser(id, { onChanged: () => { reload(); onChanged(); } })}
    >
      {label}
    </button>
  ) : <span className="break-all">{label}</span>;

  const scan = async () => {
    setScanning(true);
    setResult(null);
    try {
      const summary = await scanTrialDevices();
      setTab("pending");
      setSearch("");
      setPage(1);
      setResult(summary);
      reload();
    } catch (error) {
      toast.error(getErrorMessage(error, t("blacklist.devices.scanError")));
    } finally {
      setScanning(false);
    }
  };

  const block = async (user: TrialDeviceUser) => {
    if (user.trial_device_block_id === null) return;
    setBlockTarget(null);
    setSaving(true);
    try {
      await blockTrialDevice(user.id, user.trial_device_block_id, policy);
      toast.success(t(policy === "PAUSE" ? "blacklist.devices.pausedNotice" : "blacklist.devices.blockedNotice"));
      onChanged();
    } catch (error) {
      toast.error(getErrorMessage(error, t("blacklist.subscriptions.saveError")));
    } finally {
      reload();
      setSaving(false);
    }
  };

  const save = async (user: TrialDeviceUser) => {
    setTarget(null);
    setSaving(true);
    try {
      const result = await setTrialDeviceException(user, !exempt);
      if (!exempt && result.is_blocked) toast.success(t("blacklist.devices.stillBlocked"));
      else toast.success(t("common.saved"));
      onChanged();
    } catch (error) {
      toast.error(getErrorMessage(error, t("blacklist.subscriptions.saveError")));
    } finally {
      reload();
      setSaving(false);
    }
  };

  return (
    <BlacklistCard
      icon={Fingerprint}
      title={t("blacklist.devices.title")}
      description={t("blacklist.devices.hint")}
      action={canScan && (
        <Button variant="glass" icon={ScanSearch} isLoading={scanning} disabled={saving || scanning}
          onClick={() => void scan()}>
          {t("blacklist.devices.scan")}
        </Button>
      )}
    >
      <SectionFields>
        {canScan && (
          <p role="status" className="text-xs leading-relaxed text-muted-foreground">
            {result ? t("blacklist.devices.scanResult", { ...result }) : t("blacklist.devices.scanInfo")}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <SearchField id="trial-device-search" placeholder={t("blacklist.matches.searchPlaceholder")}
            value={search} onChange={(value) => { setSearch(value); setPage(1); }} />
          <div className="max-w-full overflow-x-auto">
          <PillTabs<Tab>
            items={[
              { key: "pending", label: t("blacklist.devices.pending") },
              { key: "blocked", label: t("blacklist.devices.blocked") },
              { key: "allowed", label: t("blacklist.devices.allowed") },
            ]}
            activeKey={tab}
            disabled={saving || scanning}
            onSelect={(key) => { setTab(key); setPage(1); setSearch(""); }}
          />
          </div>
        </div>
      </SectionFields>
      {state.kind === "loading" && <Spinner size="card" />}
      {state.kind === "error" && <ErrorState text={t("common.loadError")} />}
      {data && !data.items.length && <EmptyState text={t("blacklist.devices.empty")} />}
      {data && data.items.length > 0 && (
        <SectionRows>
          {data.items.map((user) => (
            <Row
              key={user.id}
              icon={User}
              label={account(user.id, `${user.name} #${user.id}`)}
              stackOnPhone
              description={
                <>
                  <div className="break-words">
                    {[user.username && `@${user.username}`, user.email, user.telegram_id && `Telegram ID ${user.telegram_id}`].filter(Boolean).join(" · ")}
                    {user.trial_device_block_id !== null && (
                      <div>
                        {canOpenSubscription ? (
                          <button type="button" className="underline" onClick={() => {
                            if (user.trial_device_block_id !== null) openSubscription(user.trial_device_block_id, { onChanged: reload });
                          }}>
                            {t("blacklist.devices.subscription", { id: user.trial_device_block_id })}
                          </button>
                        ) : t("blacklist.devices.subscription", { id: user.trial_device_block_id })}
                      </div>
                    )}
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    {user.matches.length ? (
                      <>
                        <span>{t("blacklist.devices.matched")}</span>
                        {user.matches.map((peer) => (
                          <span key={peer.id} className="max-w-full rounded-xl border border-glass-border bg-tint/[0.03] px-2.5 py-1">
                            {account(peer.id, `${peer.name || peer.username || ""} #${peer.id}`)}
                            {peer.trial_deleted && (
                              <span className="ml-1.5 text-muted-foreground">{t("blacklist.devices.deletedTrial")}</span>
                            )}
                          </span>
                        ))}
                      </>
                    ) : t("blacklist.devices.unavailable")}
                  </div>
                </>
              }
            >
              <div className="flex flex-wrap gap-2">
                {canEdit && <Button size="sm" variant="glass" disabled={saving || scanning} onClick={() => setTarget(user)}>{action}</Button>}
                {pending && canPause && (
                  <Button size="sm" variant="glass" disabled={saving || scanning}
                    onClick={() => { setPolicy("PAUSE"); setBlockTarget(user); }}>
                    {t("blacklist.devices.pause")}
                  </Button>
                )}
                {pending && canBlock && (
                  <Button size="sm" variant="glassDanger" disabled={saving || scanning}
                    onClick={() => { setPolicy("NONE"); setBlockTarget(user); }}>
                    {t("blacklist.devices.block")}
                  </Button>
                )}
              </div>
            </Row>
          ))}
          {data.total > 10 && (
            <div className="flex items-center justify-center gap-3 py-2">
              <Button variant="glass" disabled={page === 1} onClick={() => setPage(page - 1)}><ChevronLeft /></Button>
              <span>{page} / {Math.ceil(data.total / 10)}</span>
              <Button variant="glass" disabled={page * 10 >= data.total} onClick={() => setPage(page + 1)}><ChevronRight /></Button>
            </div>
          )}
        </SectionRows>
      )}
      {blockTarget && (
        <ConfirmDialog
          title={`${blockTarget.name} #${blockTarget.id}`}
          message={t(policy === "PAUSE" ? "blacklist.devices.pauseConfirm" : "blacklist.devices.confirmBlock")}
          confirmLabel={t(policy === "PAUSE" ? "blacklist.devices.pause" : "blacklist.devices.block")}
          cancelLabel={t("common.cancel")}
          danger
          onConfirm={() => void block(blockTarget)}
          onCancel={() => setBlockTarget(null)}
        >
          {policy !== "PAUSE" && <>
          <PillTabs
            items={choices.map((key) => ({ key, label: t(`blacklist.subscriptions.${key}`) }))}
            activeKey={policy}
            onSelect={setPolicy}
          />
          <p className="mt-2 text-sm text-muted-foreground">{t(`blacklist.devices.actions.${policy}`)}</p>
          </>}
        </ConfirmDialog>
      )}
      {target && (
        <ConfirmDialog title={`${target.name} #${target.id}`}
          message={t(exempt ? "blacklist.devices.confirmRestore" : pending ? "blacklist.devices.skip" : "blacklist.devices.confirmAllow")}
          confirmLabel={action} cancelLabel={t("common.cancel")}
          onConfirm={() => void save(target)} onCancel={() => setTarget(null)} />
      )}
    </BlacklistCard>
  );
}
