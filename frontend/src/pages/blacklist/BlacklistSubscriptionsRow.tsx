import { CreditCard, Fingerprint, ShieldBan } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getBlacklistSettings,
  updateBlacklistSettings,
  type BlacklistSubscriptionAction,
  type TrialDeviceAction,
} from "@entities/blacklist/api";
import { getErrorMessage } from "@shared/api/http";
import { allValues } from "@shared/lib/all-values";
import { toast } from "@shared/lib/toast";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { Switch } from "@shared/ui/glass/Switch";
import { Row } from "@shared/ui/glass/Row";
import { SectionRows } from "@shared/ui/glass/Section";
import { PillTabs } from "@shared/ui/PillTabs";

const TRIAL_ACTIONS = allValues<TrialDeviceAction>()(["NONE", "PAUSE", "DISABLE", "DELETE"]);
const ACTIONS = allValues<BlacklistSubscriptionAction>()(["NONE", "DISABLE", "DELETE"]);

export function BlacklistSubscriptionsRow({ canUpdate, devices = false }: { canUpdate: boolean; devices?: boolean }) {
  const { t } = useTranslation();
  const [state, , setSettings] = useAsyncResource(getBlacklistSettings);
  const [isSaving, setIsSaving] = useState(false);
  type Patch = Parameters<typeof updateBlacklistSettings>[0];
  const [pending, setPending] = useState<Patch | null>(null);

  if (state.kind !== "ready") return null;

  const save = async (patch: Patch) => {
    setIsSaving(true);
    try {
      setSettings(await updateBlacklistSettings(patch));
      toast.success(t("common.saved"));
    } catch (err) {
      toast.error(getErrorMessage(err, t("blacklist.subscriptions.saveError")));
    } finally {
      setIsSaving(false);
    }
  };

  const handleSelect = (action: BlacklistSubscriptionAction) => {
    if (action === state.data.subscription_action) return;
    const patch = { subscription_action: action };
    if (action === "DELETE") setPending(patch);
    else void save(patch);
  };

  const trialAction = state.data.trial_device_action;
  const enabled = state.data.trial_device_block_enabled;
  const disabled = !canUpdate || isSaving;
  const trialDelete = pending && !pending.subscription_action;

  return (
    <SectionRows>
      {!devices && <Row
        icon={CreditCard}
        stackOnPhone="always"
        label={t("blacklist.subscriptions.label")}
        description={t(`blacklist.subscriptions.hints.${state.data.subscription_action}`)}
      >
        {/* phone: under the text and the icon too (44px circle + 12px gap), the label column alone is too narrow for three */}
        <div className="max-md:-ml-14 max-md:w-[calc(100%+3.5rem)]">
          <PillTabs
            items={ACTIONS.map((action) => ({ key: action, label: t(`blacklist.subscriptions.${action}`) }))}
            activeKey={state.data.subscription_action}
            onSelect={handleSelect}
            disabled={!canUpdate || isSaving}
          />
        </div>
      </Row>}

      {devices && <>
      <Row
        icon={ShieldBan}
        label={t("blacklist.trialDevice.label")}
        description={t("blacklist.trialDevice.description")}
      >
        <Switch
          checked={enabled}
          disabled={disabled}
          onChange={(checked) => {
            const patch = { trial_device_block_enabled: checked };
            if (checked && trialAction === "DELETE") setPending(patch);
            else void save(patch);
          }}
        />
      </Row>
      <Row
        icon={Fingerprint}
        stackOnPhone="always"
        label={t("blacklist.trialDevice.action")}
        description={t(`blacklist.trialDevice.hints.${trialAction}`)}
      >
        <div className="max-md:-ml-14 max-md:w-[calc(100%+3.5rem)]">
          <PillTabs
            items={TRIAL_ACTIONS.map((action) => ({ key: action, label: action === "PAUSE" ? t("blacklist.devices.pause") : t(`blacklist.subscriptions.${action}`) }))}
            activeKey={trialAction}
            onSelect={(action) => {
              if (action === trialAction) return;
              const patch = { trial_device_action: action };
              if (action === "DELETE") setPending(patch);
              else void save(patch);
            }}
            disabled={disabled}
          />
        </div>
      </Row>

      </>}
      {pending && (
        <ConfirmDialog
          title={t("blacklist.subscriptions.deleteConfirmTitle")}
          message={t(trialDelete ? "blacklist.trialDevice.deleteConfirm" : "blacklist.subscriptions.deleteConfirm")}
          confirmLabel={t("blacklist.subscriptions.deleteConfirmButton")}
          cancelLabel={t("common.cancel")}
          danger
          onConfirm={() => {
            setPending(null);
            void save(pending);
          }}
          onCancel={() => setPending(null)}
        />
      )}
    </SectionRows>
  );
}
