import { ScanSearch } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { getAntifraudScan, startAntifraudScan } from "@entities/antifraud/api";
import type { AntifraudScanStatus } from "@entities/antifraud/api";
import { getErrorMessage } from "@shared/api/http";
import { toast } from "@shared/lib/toast";
import { Button } from "@shared/ui/Button";

const SCAN_POLL_MS = 3_000;

export function AntifraudScanButton({ onFinished }: { onFinished: () => void }) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<AntifraudScanStatus | null>(null);
  const [starting, setStarting] = useState(false);
  const runningId = status?.running_id ?? null;

  useEffect(() => {
    if (starting) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const next = await getAntifraudScan(controller.signal);
        if (controller.signal.aborted) return;
        if (runningId && next.running_id === null) {
          if (next.last?.id !== runningId) toast.error(t("antifraud.scanFailed"));
          onFinished();
        }
        setStatus(next);
        if (next.running_id !== runningId) return;
      } catch {
        if (controller.signal.aborted) return;
      }
      if (runningId) timer = setTimeout(() => void load(), SCAN_POLL_MS);
    };
    if (runningId) timer = setTimeout(() => void load(), SCAN_POLL_MS);
    else void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [onFinished, runningId, starting, t]);

  const start = async () => {
    setStarting(true);
    try {
      const next = await startAntifraudScan();
      setStatus(next);
      if (next.running_id === null) onFinished();
    } catch (error) {
      toast.error(getErrorMessage(error, t("antifraud.scanFailed")));
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-1">
      <Button
        variant="secondary"
        icon={ScanSearch}
        isLoading={starting || runningId !== null}
        onClick={() => void start()}
      >
        {t("antifraud.scanExisting")}
      </Button>
      {runningId !== null ? (
        <p className="text-sm text-muted-foreground">{t("antifraud.scanRunning")}</p>
      ) : status?.last && (
        <p className={status.last.failed ? "text-sm text-error" : "text-sm text-muted-foreground"}>
          {status.last.failed
            ? t("antifraud.scanFailed")
            : t("antifraud.scanFinished", status.last)}
        </p>
      )}
    </div>
  );
}
