import { ShieldAlert } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { getAntifraudSettings, updateAntifraudSettings } from "@entities/antifraud/api";
import type { AntifraudAction, AntifraudSettings } from "@entities/antifraud/api";
import { getErrorMessage } from "@shared/api/http";
import { allValues } from "@shared/lib/all-values";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { Button } from "@shared/ui/Button";
import { Switch } from "@shared/ui/glass/Switch";
import { ConfirmDialog } from "@shared/ui/ConfirmDialog";
import { SelectDropdown } from "@shared/ui/SelectDropdown";
import { Spinner } from "@shared/ui/Spinner";
import { ErrorState } from "@shared/ui/glass/EmptyState";
import { Field } from "@shared/ui/glass/Field";

const ACTIONS = allValues<AntifraudAction>()(["OBSERVE", "DISABLE_TRIAL", "BLOCK_ACCOUNT"]);


export function AntifraudSettingsCard({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation();
  const [state, , setSaved] = useAsyncResource(getAntifraudSettings);
  const [draft, setDraft] = useState<AntifraudSettings | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedNotice, setSavedNotice] = useState(false);

  const updateDraft = (value: AntifraudSettings) => {
    setError("");
    setSavedNotice(false);
    setDraft(value);
  };

  const save = async (value: AntifraudSettings) => {
    setConfirm(false);
    setIsSaving(true);
    setError("");
    try {
      setSaved(await updateAntifraudSettings(value));
      setDraft(null);
      setSavedNotice(true);
    } catch (err) {
      setError(getErrorMessage(err, t("antifraud.saveError")));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <section className="glass-panel flex flex-col gap-3 rounded-3xl p-3 sm:p-4">
      <h2 className="px-1 text-base font-semibold">{t("antifraud.settings")}</h2>
      {state.kind === "loading" && <Spinner size="card" />}
      {state.kind === "error" && <ErrorState text={t("common.loadError")} />}
      {state.kind === "ready" && (() => {
        const value = draft ?? state.data;
        const mode = value.action;
        const help = t(`antifraud.actionHelp.${value.action}`);
        const locked = !canEdit || isSaving;
        const dirty = value.window_days !== state.data.window_days || value.notify_customer !== state.data.notify_customer || value.enabled !== state.data.enabled || value.action !== state.data.action;
        return (
          <form
            className="flex max-w-lg flex-col gap-3 px-1 pb-1"
            onSubmit={(event) => {
              event.preventDefault();
              if (value.enabled && mode !== "OBSERVE") setConfirm(true);
              else void save(value);
            }}
          >
            <div className="flex items-center gap-2 text-sm font-medium">
              <Switch id="antifraud-enabled" checked={value.enabled} onChange={(enabled) => updateDraft({ ...value, enabled })} disabled={locked} />
              <label htmlFor="antifraud-enabled">{t("antifraud.enabled")}</label>
            </div>
            <div className="flex items-center gap-2 text-sm font-medium">
              <Switch id="antifraud-notify" checked={value.notify_customer ?? true} onChange={(notify_customer) => updateDraft({ ...value, notify_customer })} disabled={locked} />
              <label htmlFor="antifraud-notify">{t("antifraud.notifyCustomer")}</label>
            </div>
            <p className="text-sm text-muted-foreground">{t("antifraud.priority")}</p>
            <Field label={t("antifraud.windowDays")} htmlFor="antifraud-days">
              <input id="antifraud-days" className="rounded-lg border p-2" type="number" min={1} max={365} required disabled={locked} value={value.window_days || ""} onChange={(event) => updateDraft({ ...value, window_days: Number(event.target.value) })} />
            </Field>
            <Field label={t("antifraud.automaticAction")} htmlFor="antifraud-action" hint={help}>
              <SelectDropdown
                id="antifraud-action"
                icon={ShieldAlert}
                placeholder={t("antifraud.automaticAction")}
                value={mode}
                options={[
                  ...ACTIONS.map((action) => ({ value: action, label: t(`antifraud.action.${action}`) })),
                ]}
                disabled={locked || !value.enabled}
                onChange={(selected) => {
                  const action = ACTIONS.find((item) => item === selected);
                  if (action) updateDraft({ ...value, action });
                }}
              />
            </Field>
            {canEdit && <Button className="self-start" type="submit" variant="glassAccent" isLoading={isSaving} disabled={!dirty}>{t("common.save")}</Button>}
            {error && <p role="alert" className="text-sm text-error">{error}</p>}
            {savedNotice && <p role="status" className="text-sm text-success">{t("common.saved")}</p>}
            {confirm && (
              <ConfirmDialog
                title={t("antifraud.automaticAction")}
                message={help}
                cancelLabel={t("common.cancel")}
                confirmLabel={t("common.save")}
                danger
                onCancel={() => setConfirm(false)}
                onConfirm={() => void save(value)}
              />
            )}
          </form>
        );
      })()}
    </section>
  );
}
