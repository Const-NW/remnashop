import { Check, ChevronLeft, ChevronRight, Filter, RefreshCw, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { acknowledgeNetworkIncident, ANTIFRAUD_PAGE_SIZE, getNetworkReport } from "@entities/antifraud/api";
import type { NetworkSample } from "@entities/antifraud/api";
import type en from "@shared/i18n/locales/en.json";
import { formatDateTime } from "@shared/lib/relative-time";
import { useAsyncResource } from "@shared/lib/use-async-resource";
import { Button } from "@shared/ui/Button";
import { ListRow } from "@shared/ui/ListRow";
import { SelectDropdown } from "@shared/ui/SelectDropdown";

export function NetworkMonitor({ canReview }: { canReview: boolean }) {
  const { t, i18n } = useTranslation();
  const [state, reload] = useAsyncResource(getNetworkReport);
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("all");
  const [source, setSource] = useState("");
  const [selected, select] = useState("");
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [offset, setOffset] = useState(0);
  const label = (key: string) => t(`antifraud.network.${key}` as `antifraud.network.${keyof typeof en["antifraud"]["network"]}`);
  const date = (time: number) => formatDateTime(new Date(time * 1000).toISOString(), i18n.language);
  const report = state.kind === "ready" ? state.data : null;
  const data = report?.data;

  useEffect(() => {
    if (!data) return;
    const timer = window.setInterval(() => {
      if (!document.hidden && !pending) reload();
    }, 60_000);
    return () => window.clearInterval(timer);
  }, [data, pending, reload]);

  if (state.kind === "loading" || report?.state === "disabled") return null;
  const refresh = <Button variant="glass" icon={RefreshCw} onClick={reload}>{t("antifraud.refresh")}</Button>;
  if (!data || !report) return (
    <section className="glass-panel flex flex-wrap items-center justify-between gap-3 rounded-3xl p-4">
      <span role="status">{label("unavailable")}</span>{refresh}
    </section>
  );
  const seen = new Set(report.seen);
  const items = data.items.filter((x) => (!source || source === x.src)
    && (filter === "all" || x.kind === filter || (filter === "new" && !seen.has(x.id))
      || (filter === "seen" && seen.has(x.id))));
  const first = Math.min(offset, Math.max(0, Math.floor((items.length - 1) / ANTIFRAUD_PAGE_SIZE) * ANTIFRAUD_PAGE_SIZE));
  const visible = items.slice(first, first + ANTIFRAUD_PAGE_SIZE);
  const current = visible.find((x) => x.id === selected);
  const change = (next: string, src = "") => {
    setOffset(0);
    select("");
    setFailed(false);
    setSource(src);
    setFilter(next);
  };
  const mark = async (item: NetworkSample) => {
    setPending(true);
    setFailed(false);
    try {
      await acknowledgeNetworkIncident(item.id);
      reload();
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  };

  return (
    <section className="glass-panel flex flex-col gap-3 rounded-3xl p-3 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-base font-semibold"><ShieldCheck className="size-4" />{label("title")}</h2>
        <span className="text-sm text-muted-foreground">{label("mode")}</span>
        {refresh}
      </div>
      {report.state !== "ready" && <p role="alert" className="text-sm text-error">{label("stale")}</p>}
      <p className="text-xs text-muted-foreground">
        {label("updated")} · {date(data.last_ok)} · {label("snapshot")} · {date(data.snapshot)} · {label("gaps")} · {data.gaps}
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4">
        {data.totals.map((row) => (
          <div key={row.kind} className="flex flex-col gap-1 rounded-2xl bg-tint/[0.05] p-3">
            <span className="text-sm">{label(row.kind)}</span>
            <span className="text-sm"><b className="text-xl">{row.today}</b> · {label("today")}</span>
            <span className="text-xs text-muted-foreground">{label("previous")} · {row.yesterday}</span>
          </div>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">{label("context")}</p>
      <Button variant="glass" className="self-start" onClick={() => setOpen(!open)}>
        {label(open ? "close" : "open")} · {data.items.length}
      </Button>
      {open && <>
        <div className="flex flex-wrap items-center gap-2">
          <SelectDropdown icon={Filter} value={filter} placeholder={label("all")}
            options={["all", "new", "seen", "probe", "python", "active"].map((value) => ({ value, label: label(value) }))}
            onChange={(next) => change(next, source)} />
          {source && <span>{label("source")} · {source.slice(0, 8)}</span>}
          {(source || filter !== "all") && <Button variant="glass" onClick={() => change("all")}>{label("reset")}</Button>}
        </div>
        {data.truncated && <p>{label("truncated")}</p>}
        {!items.length && <p>{label("empty")}</p>}
        {visible.map((item) => (
          <div key={item.id}>
            <ListRow selected={item.id === selected} className="flex flex-wrap items-center justify-between gap-2 p-3"
              onClick={() => { select(item.id === selected ? "" : item.id); setFailed(false); }}>
              <span className="text-sm font-medium">{label(item.kind)} · {item.src.slice(0, 8)}</span>
              {seen.has(item.id) && <span className="text-xs">{label("reviewed")}</span>}
              <span className="text-xs text-muted-foreground">{date(item.ts)}</span>
            </ListRow>
            {current?.id === item.id && (
              <div className="flex flex-col gap-2 px-3 py-2 text-sm">
                <p>{item.reason.split(/[,|]/).map(label).join(" · ")}</p>
                {item.kind === "probe" && <p>{label("hits")} · {item.hits}</p>}
                {item.kind === "python" && <p>{label("caveat")}</p>}
                {item.historical === 1 && <p>{label("archive")}</p>}
                {item.protected === 1 && <p>{label("protected")}</p>}
                <div className="flex flex-wrap gap-2">
                  <Button variant="glass" onClick={() => change("all", item.src)}>{label("related")}</Button>
                  {canReview && !seen.has(item.id) && report.state === "ready" && (
                    <Button variant="glassAccent" icon={Check} disabled={pending} onClick={() => void mark(item)}>{label("mark")}</Button>
                  )}
                </div>
                {canReview && <p className="text-xs text-muted-foreground">{label("help")}</p>}
                {failed && <p role="alert">{label("failed")}</p>}
              </div>
            )}
          </div>
        ))}
        {items.length > ANTIFRAUD_PAGE_SIZE && <div className="flex flex-wrap gap-2">
          <Button variant="glass" icon={ChevronLeft} disabled={!first} onClick={() => setOffset(first - ANTIFRAUD_PAGE_SIZE)}>{t("antifraud.previousPage")}</Button>
          <Button variant="glass" icon={ChevronRight} disabled={first + visible.length >= items.length} onClick={() => setOffset(first + ANTIFRAUD_PAGE_SIZE)}>{t("antifraud.nextPage")}</Button>
        </div>}
      </>}
    </section>
  );
}
