import { Clock, Hash, Layers, ShieldAlert, User } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { getAntifraudIncident, reviewAntifraudIncident } from "@entities/antifraud/api";
import type { AntifraudDecision, AntifraudStatus } from "@entities/antifraud/api";
import { OpenUserFooter } from "@features/open-user/OpenUserFooter";
import { getErrorMessage } from "@shared/api/http";
import { allValues } from "@shared/lib/all-values";
import { formatDateTime } from "@shared/lib/relative-time";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { Badge } from "@shared/ui/Badge";
import type { BadgeTone } from "@shared/ui/Badge";
import { usePermissions } from "@entities/user/use-current-user";
import { blockTrialDevice, setTrialDeviceException } from "@entities/blacklist/api";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { toast } from "@shared/lib/toast";
import { Button } from "@shared/ui/Button";
import { InfoRow } from "@shared/ui/InfoRow";
import { Modal } from "@shared/ui/Modal";
import { SelectDropdown } from "@shared/ui/SelectDropdown";
import { Spinner } from "@shared/ui/Spinner";
import { GLASS_DIALOG_BODY_CLASS } from "@shared/ui/classes";
import { DialogCard } from "@shared/ui/glass/DialogCard";
import { DialogHeader } from "@shared/ui/glass/DialogHeader";
import { ErrorState } from "@shared/ui/glass/EmptyState";
import { Field } from "@shared/ui/glass/Field";
import { TextArea } from "@shared/ui/glass/Input";

const DECISIONS = allValues<AntifraudDecision>()(["CONFIRM", "DISMISS", "DISABLE_TRIAL", "BLOCK_ACCOUNT"]);
const STATUS_TONE: Record<AntifraudStatus, BadgeTone> = {
  OPEN: "warning", PENDING: "accent", CONFIRMED: "success", DISMISSED: "neutral",
};
const ACTION_POLL_MS = 5_000;
const NOTE_MAX_LENGTH = 500;

export function IncidentStatus({ status }: { status: AntifraudStatus }) {
  const { t } = useTranslation();
  return <Badge tone={STATUS_TONE[status]}>{t(`antifraud.status.${status}`)}</Badge>;
}

export function AntifraudIncidentDialog({ incidentId, canReview, canEnforce, onUpdated, onClose }: {
  incidentId: number;
  canReview: boolean;
  canEnforce: boolean;
  onUpdated: () => void;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [state, reload, setIncident] = useAsyncResource(
    (signal) => getAntifraudIncident(incidentId, signal), { deps: [incidentId] },
  );
  const [note, setNote] = useState("");
  const [decision, setDecision] = useState<AntifraudDecision>("CONFIRM");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const incident = state.kind === "ready" ? state.data : null;
  const permissions = usePermissions();
  const [confirm, setConfirm] = useState<"pause" | "allow" | null>(null);
  const manage = async () => {
    if (!incident?.user_id || !incident.subscription_id || !confirm || busy) return;
    setBusy(true);
    try {
      if (confirm === "pause") {
        await blockTrialDevice(incident.user_id, incident.subscription_id, "PAUSE");
        toast.success(t("blacklist.devices.pausedNotice"));
      } else {
        await setTrialDeviceException({ id: incident.user_id, trial_device_block_id: incident.subscription_id }, true);
        toast.success(t("common.saved"));
      }
      onUpdated();
      onClose();
    } catch {
      toast.error(t("antifraud.reviewError"));
    } finally {
      setBusy(false);
      setConfirm(null);
    }
  };
  const pending = incident?.status === "PENDING";

  useEffect(() => {
    if (!pending) return;
    const timer = window.setInterval(reload, ACTION_POLL_MS);
    return () => {
      window.clearInterval(timer);
      onUpdated();
    };
  }, [pending, reload, onUpdated]);

  const review = async () => {
    setBusy(true);
    setError("");
    try {
      setIncident(await reviewAntifraudIncident(incidentId, decision, note));
      onUpdated();
    } catch (err) {
      setError(getErrorMessage(err, t("antifraud.reviewError")));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal onClose={onClose} size="lg" scrollable>
      <DialogHeader icon={ShieldAlert} title={t("antifraud.repeatedTrial")} id={incidentId} />
      <div className={GLASS_DIALOG_BODY_CLASS}>
        {state.kind === "loading" && <Spinner size="card" />}
        {state.kind === "error" && <ErrorState text={t("common.loadError")} />}
        {incident && (
          <>
            <DialogCard title={<IncidentStatus status={incident.status} />}>
              <InfoRow icon={User} label={t("antifraud.customer")} mono>{incident.user_id ?? t("common.none")}</InfoRow>
              <InfoRow icon={Layers} label={t("antifraud.subscription")} mono>{incident.subscription_id ?? t("common.none")}</InfoRow>
              <InfoRow icon={Layers} label={t("antifraud.previousSubscription")} mono>{incident.previous_subscription_id ?? t("common.none")}</InfoRow>
              <InfoRow icon={Clock} label={t("antifraud.previousSeen")}>{formatDateTime(incident.previous_seen_at, i18n.language)}</InfoRow>
              <InfoRow icon={Clock} label={t("antifraud.firstSeen")}>{formatDateTime(incident.first_seen_at, i18n.language)}</InfoRow>
              <InfoRow icon={Hash} label={t("antifraud.fingerprint")} copyValue={incident.fingerprint} mono>
                <span className="truncate">{incident.fingerprint}</span>
              </InfoRow>
            </DialogCard>
            {(incident.action || incident.review_note || incident.reviewed_at || incident.failure) && (
              <DialogCard title={t("antifraud.review")} variant="form">
                {incident.action && <p className="text-sm">{t(`antifraud.action.${incident.action}`)}{incident.automatic && ` · ${t("antifraud.automatic")}`}</p>}
                {incident.review_note && <p className="whitespace-pre-wrap break-words text-sm text-muted-foreground">{incident.review_note}</p>}
                {incident.reviewed_at && <p className="text-xs text-muted-foreground">{formatDateTime(incident.reviewed_at, i18n.language)}{incident.reviewed_by_id != null && ` · #${incident.reviewed_by_id}`}</p>}
                {incident.failure && <p role="alert" className="text-sm text-warning">{t(`antifraud.failure.${incident.failure}`)}</p>}
              </DialogCard>
            )}
            {incident.status === "OPEN" && incident.user_id && incident.subscription_id && permissions.includes("TRIAL_DEVICES_VIEW") && (
              <div className="flex flex-wrap gap-2">
                {permissions.includes("TRIAL_DEVICES_BLOCK") && permissions.includes("SUBSCRIPTIONS_HOLD_PLACE") && (
                  <Button variant="glass" disabled={busy} onClick={() => setConfirm("pause")}>{t("blacklist.devices.pause")}</Button>
                )}
                {permissions.includes("TRIAL_DEVICES_EXCEPTION") && permissions.includes("USERS_UNBLOCK") && permissions.includes("BLACKLIST_SETTINGS_UPDATE") && (
                  <Button variant="glass" disabled={busy} onClick={() => setConfirm("allow")}>{t("blacklist.devices.allow")}</Button>
                )}
              </div>
            )}
            {confirm && <ConfirmDialog title={t("antifraud.repeatedTrial")}
              message={t(confirm === "pause" ? "blacklist.devices.pauseConfirm" : "blacklist.devices.confirmAllow")}
              confirmLabel={t(confirm === "pause" ? "blacklist.devices.pause" : "blacklist.devices.allow")}
              cancelLabel={t("common.cancel")} onConfirm={() => void manage()} onCancel={() => setConfirm(null)} />}
            {canReview && incident.status === "OPEN" && (
              <DialogCard title={t("antifraud.review")} variant="form">
                <form className="flex flex-col gap-3" onSubmit={(event) => { event.preventDefault(); void review(); }}>
                  <Field label={t("antifraud.decision")} htmlFor="antifraud-decision">
                    <SelectDropdown
                      id="antifraud-decision"
                      icon={ShieldAlert}
                      placeholder={t("antifraud.decision")}
                      value={decision}
                      disabled={busy}
                      options={DECISIONS.filter((item) => canEnforce || item === "CONFIRM" || item === "DISMISS")
                        .map((item) => ({ value: item, label: t(`antifraud.decisionLabel.${item}`) }))}
                      onChange={(value) => {
                        const next = DECISIONS.find((item) => item === value);
                        if (next) setDecision(next);
                      }}
                    />
                  </Field>
                  <Field label={t("antifraud.note")} htmlFor="antifraud-note">
                    <TextArea id="antifraud-note" rows={3} maxLength={NOTE_MAX_LENGTH} value={note} onChange={(event) => setNote(event.target.value)} />
                  </Field>
                  {error && <p role="alert" className="text-sm text-error">{error}</p>}
                  <Button type="submit" className="self-start" variant="glassAccent" isLoading={busy}>{t("common.save")}</Button>
                </form>
              </DialogCard>
            )}
          </>
        )}
      </div>
      {incident?.user_id && (
        <OpenUserFooter
          links={[{ label: t("antifraud.openCustomer"), icon: User, user: { id: incident.user_id } }, { label: t("antifraud.previousCustomer"), icon: User, user: incident.previous_user_id ? { id: incident.previous_user_id } : null }]}
        />
      )}
    </Modal>
  );
}
