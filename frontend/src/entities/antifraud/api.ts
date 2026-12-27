import { apiGet, apiPost, apiPut } from "@shared/api/http";
import type { ApiSchema } from "@shared/api/schemas";

export const ANTIFRAUD_PAGE_SIZE = 25;

export type AntifraudAction = ApiSchema<"AntifraudAction">;
export type AntifraudDecision = ApiSchema<"AntifraudDecision">;
export type AntifraudIncident = ApiSchema<"AntifraudIncidentResponse">;
export type AntifraudScanStatus = ApiSchema<"AntifraudScanStatusResponse">;
export type AntifraudSettings = ApiSchema<"AntifraudSettingsResponse">;
export type AntifraudStatus = ApiSchema<"AntifraudStatus">;

export function getAntifraudScan(signal?: AbortSignal) {
  return apiGet<AntifraudScanStatus>("/antifraud/scan", signal);
}

export function startAntifraudScan() {
  return apiPost<AntifraudScanStatus, undefined>("/antifraud/actions/scan", undefined);
}

export function listAntifraudIncidents(page: number, status: AntifraudStatus | "", signal?: AbortSignal) {
  const params = new URLSearchParams({ page: String(page), page_size: String(ANTIFRAUD_PAGE_SIZE) });
  if (status) params.set("status", status);
  return apiGet<ApiSchema<"AntifraudIncidentPageResponse">>(`/antifraud/incidents?${params}`, signal);
}

export function getAntifraudIncident(id: number, signal?: AbortSignal) {
  return apiGet<AntifraudIncident>(`/antifraud/incidents/${id}`, signal);
}

export function reviewAntifraudIncident(id: number, decision: AntifraudDecision, note: string) {
  return apiPost<AntifraudIncident, ApiSchema<"ReviewAntifraudIncidentRequest">>(
    `/antifraud/incidents/${id}/actions/review`, { decision, note },
  );
}

export function getAntifraudSettings(signal?: AbortSignal) {
  return apiGet<AntifraudSettings>("/antifraud/settings", signal);
}

export function updateAntifraudSettings(settings: ApiSchema<"AntifraudSettingsRequest">) {
  return apiPut<AntifraudSettings, ApiSchema<"AntifraudSettingsRequest">>("/antifraud/settings", settings);
}

export type NetworkSample = ApiSchema<"NetworkSample">;

export function getNetworkReport(signal?: AbortSignal) {
  return apiGet<ApiSchema<"NetworkReport">>("/antifraud/network", signal);
}

export function acknowledgeNetworkIncident(id: string) {
  return apiPost<void, undefined>(`/antifraud/network/${encodeURIComponent(id)}/actions/acknowledge`, undefined);
}

export type GuardReport = ApiSchema<"GuardReport">;
export type GuardCommand = ApiSchema<"GuardCommand">;

export function getGuard() {
  return apiGet<GuardReport>("/antifraud/guard");
}

export function updateGuard(command: GuardCommand) {
  return apiPut<GuardReport, GuardCommand>("/antifraud/guard", command);
}
