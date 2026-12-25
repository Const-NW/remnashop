from typing import NamedTuple

from loguru import logger
from remnapy import RemnawaveSDK

from app.core.actor import Actor
from app.core.db.uow import UnitOfWork
from app.core.exceptions import RemnawavePanelUnavailableError
from app.core.security.permissions import Permission, PermissionPolicy
from app.core.trial_inventory import device_key, inventory, sorting
from app.core.usecase import UseCase
from app.modules.subscriptions.dto import TrialScanDto
from app.modules.users import UserRepository


class Page(NamedTuple):
    scanned: int
    total: int
    bindings: tuple[tuple[bytes, int], ...]


class ScanTrialDevicesUseCase(UseCase[None, TrialScanDto]):
    """A manual inventory pass never enters the webhook enforcement path."""

    required_permission = Permission.TRIAL_DEVICES_SCAN

    def __init__(
        self, remnawave_sdk: RemnawaveSDK, user_repository: UserRepository, uow: UnitOfWork
    ) -> None:
        self._panel = remnawave_sdk
        self._users = user_repository
        self._uow = uow

    async def _page(self, offset: int) -> Page:
        page = await self._panel.hwid.get_hwid_users(size=500, start=offset, sorting=sorting())
        return Page(
            len(page.devices),
            int(page.total),
            tuple(
                (key, d.user_id) for d in page.devices if (key := device_key(d.hwid)) is not None
            ),
        )

    async def _execute(self, actor: Actor, data: None) -> TrialScanDto:
        PermissionPolicy.require(actor, Permission.TRIAL_DEVICES_VIEW)
        PermissionPolicy.require(actor, Permission.SUBSCRIPTIONS_DEVICES_VIEW)
        try:
            count, groups = await inventory(self._page)
        except Exception as exc:
            raise RemnawavePanelUnavailableError("Could not read device inventory") from exc

        async with self._uow:
            matched, added, updated = await self._users.reconcile_trial_inventory(groups)
        logger.info(
            f"{actor.log} HWID scan: {count} rows, {matched} groups, {added} new, {updated} updated"
        )
        return TrialScanDto(devices=count, groups=matched, added=added, updated=updated)
