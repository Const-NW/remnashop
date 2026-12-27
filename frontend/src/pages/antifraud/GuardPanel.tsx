import { useState } from "react";
import { useTranslation } from "react-i18next";

import { getGuard, updateGuard } from "@entities/antifraud/api";
import type { GuardCommand, GuardReport } from "@entities/antifraud/api";
import { Button } from "@shared/ui/Button";

export function GuardPanel({ edit }: { edit: boolean }) {
  const { t } = useTranslation();
  const [report, setReport] = useState<GuardReport>();
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [release, setRelease] = useState("");
  const [confirm, setConfirm] = useState(false);
  const run = async (cmd?: GuardCommand) => {
    setPending(true);
    setFailed(false);
    setConfirm(false);
    setRelease("");
    try {
      setReport(await (cmd ? updateGuard(cmd) : getGuard()));
    } catch {
      setReport(undefined);
      setFailed(true);
    } finally {
      setPending(false);
    }
  };
  const date = (ts: number) => ts ? new Date(ts * 1000).toLocaleString() : "—";
  return (
    <section className="glass-panel flex flex-col gap-3 rounded-3xl p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Fail2ban · {report ? t(`antifraud.guard.${report.policy.mode}`) : t("antifraud.guard.title")}</h2>
        <Button variant="glass" disabled={pending} onClick={() => void run()}>
          {report ? t("antifraud.refresh") : t("antifraud.guard.connect")}
        </Button>
      </div>
      {failed && <p role="alert">{t("antifraud.guard.error")}</p>}
      {report && <>
        <p className="text-sm">{t("antifraud.guard.rule")}</p>
        <p className="text-xs">{t("antifraud.guard.last")} · {date(report.last_event)}</p>
        <p className="text-xs">{t("antifraud.guard.metrics")} · {report.metrics.received} / {report.metrics.dropped} / {report.metrics.stale} / {report.metrics.invalid}</p>
        {!report.armed && <p role="status">{t("antifraud.guard.lock")}</p>}
        <form key={report.revision} onSubmit={(e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          const enforce = fields.get("enforce") === "on";
          if (enforce && !confirm) { setConfirm(true); return; }
          void run({ revision: report.revision, policy: {
            mode: enforce ? "enforce" : "observe",
            durations: fields.getAll("minutes").map(Number),
            threshold: Number(fields.get("threshold")),
            window: Number(fields.get("window")),
            allow: String(fields.get("allow")).split(/[\s,]+/).filter(Boolean),
          } });
        }}>
          <fieldset disabled={pending || !edit} className="flex flex-col gap-3 text-sm" onChange={() => setConfirm(false)}>
            <div className="flex flex-wrap gap-3">
              <label>{t("antifraud.guard.paths")} <input className="w-20 rounded-lg bg-tint/10 p-2" name="threshold" type="number" required min={3} max={50} defaultValue={report.policy.threshold} /></label>
              <label>{t("antifraud.guard.seconds")} <input className="w-20 rounded-lg bg-tint/10 p-2" name="window" type="number" required min={10} max={600} defaultValue={report.policy.window} /></label>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {t("antifraud.guard.durations")}
              {report.policy.durations.map((minutes, i) => (
                <label key={i}>{i + 1}{i === 2 ? "+" : ""} · <input name="minutes" type="number" required min={1} max={10080} defaultValue={minutes} className="w-24 rounded-lg bg-tint/10 p-2" /></label>
              ))}
            </div>
            <label>{t("antifraud.guard.allow")}
              <textarea name="allow" className="mt-1 block w-full rounded-xl bg-tint/10 p-2" defaultValue={report.policy.allow.join("\n")} />
            </label>
            <label><input type="checkbox" name="enforce" disabled={!report.armed} defaultChecked={report.policy.mode === "enforce"} /> {t("antifraud.guard.enable")}</label>
            {confirm && <p role="alert">{t("antifraud.guard.warning")}</p>}
            {edit && <Button type="submit" variant="glassAccent">{confirm ? t("antifraud.guard.confirm") : t("antifraud.guard.save")}</Button>}
          </fieldset>
        </form>
        {report.armed && <h3>{t("antifraud.guard.active")} · {report.active.length}</h3>}
        {report.active.map((entry) => (
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm" key={entry.ip}>
            <span className="break-all">{entry.ip} · {t(`antifraud.guard.${entry.reason}`)} · {date(entry.until)}</span>
            <div className="basis-full text-xs">
              {t("antifraud.guard.accounts")} · {report.accounts[entry.ip]?.length ?
                report.accounts[entry.ip].map((row) => (
                  <div key={row.user_id}>#{row.user_id} · {row.status} · {date(row.seen)}</div>
                )) : t("antifraud.guard.unknown")}
            </div>
            {edit && <Button variant="glass" disabled={pending} onClick={() => {
              if (release !== entry.ip) setRelease(entry.ip);
              else void run({ revision: report.revision, release: entry.ip });
            }}>{release === entry.ip ? t("antifraud.guard.confirm") : t("antifraud.guard.unban")}</Button>}
          </div>
        ))}
        <details>
          <summary className="cursor-pointer">{t("antifraud.guard.log")} · {report.history.length}</summary>
          <div className="max-h-80 overflow-auto">
            {report.history.map((entry, index) => (
              <div className="border-b border-current/10 py-2 text-sm break-all" key={index}>
                {date(entry.at)} · {t(`antifraud.guard.${entry.reason}`)} · {entry.actor ? "#" + entry.actor : ""}
                {entry.reason !== "policy" && entry.ip} · {entry.simulated ? t("antifraud.guard.observe") : t("antifraud.guard.enforce")}
                {entry.until > entry.at && <> → {date(entry.until)}</>}
              </div>
            ))}
          </div>
        </details>
      </>}
    </section>
  );
}
