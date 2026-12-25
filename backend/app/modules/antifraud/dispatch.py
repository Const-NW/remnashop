from typing import Protocol


class RecordTrialDeviceDispatch(Protocol):
    async def kiq(self, *, subscription_id: int, hwid: str, first_seen_at: str) -> object: ...


class ApplyAntifraudActionDispatch(Protocol):
    async def kiq(self, *, incident_id: int) -> object: ...


class RunAntifraudScanDispatch(Protocol):
    async def kiq(self, *, scan_id: str) -> object: ...
