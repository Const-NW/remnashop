from collections.abc import Awaitable, Callable
from hashlib import sha256
from typing import Optional, Protocol

from remnapy.models import TableSort


class DevicePage(Protocol):
    @property
    def scanned(self) -> int: ...
    @property
    def total(self) -> int: ...
    @property
    def bindings(self) -> tuple[tuple[bytes, int], ...]: ...


def sorting() -> list[TableSort]:
    return [TableSort(id=key, desc=False) for key in ("createdAt", "userId", "hwid")]


def device_key(hwid: str) -> Optional[bytes]:
    if not hwid or len(hwid) > 64 or hwid != hwid.strip():
        return None
    return sha256(hwid.encode()).digest()


async def inventory(
    fetch: Callable[[int], Awaitable[DevicePage]],
) -> tuple[int, dict[bytes, set[int]]]:
    devices = 0
    initial_total: Optional[int] = None
    groups: dict[bytes, set[int]] = {}
    while True:
        page = await fetch(devices)
        if not page.scanned and devices < page.total:
            raise ValueError(f"The panel returned an empty HWID page at offset {devices}")
        _collect(groups, page.bindings)
        devices += page.scanned
        if initial_total is None:
            initial_total = page.total
        if page.total != initial_total or devices > initial_total:
            raise ValueError("Device inventory changed during scan")
        if devices == initial_total:
            break

    return devices, groups


def _collect(groups: dict[bytes, set[int]], bindings: tuple[tuple[bytes, int], ...]) -> None:
    for digest, user_id in bindings:
        owners = groups.setdefault(digest, set())
        if user_id in owners:
            raise ValueError("Device inventory shifted during scan")
        owners.add(user_id)
