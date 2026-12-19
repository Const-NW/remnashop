from collections import defaultdict
from hashlib import sha256
from typing import Optional

from loguru import logger
from remnapy import RemnawaveSDK

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.exceptions import RemnawavePanelUnavailableError
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.usecase import UseCase
from app.modules.subscriptions.dto import TrialScanDto
from app.modules.users import UserRepository


class ScanTrialDevicesUseCase(UseCase[None, TrialScanDto]):
    """A manual inventory pass never enters the webhook enforcement path."""

    required_permission = Permission.TRIAL_DEVICES_SCAN

    def __init__(
        self, remnawave_sdk: RemnawaveSDK, user_repository: UserRepository, uow: UnitOfWork
    ) -> None:
        self._panel = remnawave_sdk
        self._users = user_repository
        self._uow = uow

    async def _inventory(self) -> tuple[int, dict[bytes, set[int]]]:
        devices: dict[bytes, set[int]] = defaultdict(set)
        offset = 0
        total: Optional[int] = None
        while total is None or offset < total:
            page = await self._panel.hwid.get_hwid_users(size=1000, start=offset)
            if total is None:
                total = int(page.total)
            if total != page.total or (not page.devices and offset < total):
                raise RemnawavePanelUnavailableError("Device inventory changed during scan")
            for device in page.devices:
                if device.hwid.strip():
                    group = devices[sha256(device.hwid.encode()).digest()]
                    if device.user_id in group:
                        raise RemnawavePanelUnavailableError("Device inventory shifted during scan")
                    group.add(device.user_id)
            offset += len(page.devices)
        if offset != total:
            raise RemnawavePanelUnavailableError("Incomplete device inventory")
        return offset, devices

    async def _execute(self, actor: Actor, data: None) -> TrialScanDto:
        PermissionPolicy.require(actor, Permission.TRIAL_DEVICES_VIEW)
        PermissionPolicy.require(actor, Permission.SUBSCRIPTIONS_DEVICES_VIEW)
        try:
            count, groups = await self._inventory()
        except Exception as exc:
            raise RemnawavePanelUnavailableError("Could not read device inventory") from exc

        candidates: dict[int, tuple[int, set[int]]] = {}
        matched = 0
        async with self._uow:
            bindings = await self._users.trial_device_bindings(
                {panel_id for group in groups.values() for panel_id in group}
            )
            current = {
                digest: dict(bindings[key] for key in group if key in bindings)
                for digest, group in groups.items()
            }
            archived = await self._users.remember_trial_devices(
                {digest: owners for digest, owners in current.items() if owners}
            )
            for digest, live in current.items():
                trials = archived.get(digest, {})
                if len(trials) < 2:
                    continue
                matched += 1
                # Same ordering as the webhook: the oldest trial is evidence only.
                first = min(trials.values())
                for owner, trial in live.items():
                    if owner in trials and trial > first:
                        candidates.setdefault(owner, (trial, set()))[1].update(
                            trials.keys() - {owner}
                        )
            added, updated = await self._users.queue_trial_matches(candidates)
        logger.info(
            f"{actor.log} HWID scan: {count} rows, {matched} groups, {added} new, {updated} updated"
        )
        return TrialScanDto(devices=count, groups=matched, added=added, updated=updated)
