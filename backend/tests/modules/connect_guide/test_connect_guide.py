from typing import Any, Optional
from uuid import uuid4

import pytest
from pydantic import ValidationError
from remnapy.exceptions import ApiError as RemnawaveApiError
from remnapy.exceptions import ApiErrorResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.uow import UnitOfWork
from app.core.enums import Role
from app.core.error_codes import ErrorCode
from app.core.exceptions import ConflictError
from app.modules.connect_guide.catalog import ConnectCatalog, DeepLinkButton
from app.modules.connect_guide.defaults import DEFAULT_CATALOG
from app.modules.connect_guide.dto import (
    DEFAULT_PANEL_CONFIG_UUID,
    PanelBrandingDto,
    PanelState,
    UpdateConnectGuideDto,
)
from app.modules.connect_guide.panel_format import platforms_hash, to_panel_config
from app.modules.connect_guide.panel_sync import GuidePanelSync
from app.modules.connect_guide.repository import ConnectGuideRepository
from app.modules.connect_guide.usecases import (
    GetConnectGuideUseCase,
    GetPublicConnectGuideUseCase,
    PushConnectGuideUseCase,
    ResetConnectGuideUseCase,
    UpdateConnectGuideUseCase,
)
from app.modules.users.dto import UserDto
from tests.fakes.events import RecordingEventPublisher
from tests.fakes.subpage_configs import FakePanelSubpageConfigs, FakeShopBranding

OWNER = UserDto(name="owner", role=Role.OWNER)


def _catalog(button: dict[str, Any]) -> dict[str, Any]:
    return {
        "platforms": [
            {
                "id": "ios",
                "apps": [
                    {
                        "id": "happ",
                        "name": "Happ",
                        "steps": [{"title": {"en": "Add"}, "icon": "plus", "buttons": [button]}],
                    }
                ],
            }
        ]
    }


def test_default_catalog_covers_every_platform() -> None:
    assert len(DEFAULT_CATALOG.platforms) == 7
    # the default goes through the same validation as a dashboard write
    assert ConnectCatalog.model_validate(DEFAULT_CATALOG.model_dump(mode="json")) == DEFAULT_CATALOG


def test_the_default_happ_on_a_tv_has_no_app_link() -> None:
    # tapped on a phone, it would add the subscription to that phone
    tvs = [p for p in DEFAULT_CATALOG.platforms if p.id in ("androidtv", "appletv")]
    happ = [app for p in tvs for app in p.apps if app.id == "happ"]
    assert len(happ) == 2
    for app in happ:
        kinds = [button.kind for step in app.steps for button in step.buttons]
        assert kinds == ["external", "copy_link"]


@pytest.mark.parametrize(
    "button",
    [
        {"kind": "external", "label": {"en": "Get"}, "url": "http://example.com"},
        {"kind": "external", "label": {"en": "Get"}, "url": "javascript:alert(1)"},
        {"kind": "deep_link", "label": {"en": "Add"}, "template": "happ://add/", "encode": "raw"},
        {
            "kind": "deep_link",
            "label": {"en": "Add"},
            "template": "javascript:{{SUBSCRIPTION_LINK}}",
            "encode": "raw",
        },
        {
            "kind": "deep_link",
            "label": {"en": "Add"},
            "template": "https://evil.example/?u={{SUBSCRIPTION_LINK}}",
            "encode": "component",
        },
        {
            "kind": "deep_link",
            "label": {"en": "Add"},
            "template": "intent://{{SUBSCRIPTION_LINK}}#Intent;end",
            "encode": "raw",
        },
        {"kind": "copy_link", "label": {}},
    ],
)
def test_catalog_refuses_unsafe_buttons(button: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ConnectCatalog.model_validate(_catalog(button))


def test_catalog_refuses_duplicates_and_two_recommended_apps() -> None:
    app = {
        "id": "happ",
        "name": "Happ",
        "featured": True,
        "steps": [{"title": {"en": "x"}, "icon": "plus"}],
    }
    with pytest.raises(ValidationError):
        ConnectCatalog.model_validate({"platforms": [{"id": "ios", "apps": [app, app]}]})
    with pytest.raises(ValidationError):
        ConnectCatalog.model_validate(
            {"platforms": [{"id": "ios", "apps": [app, {**app, "id": "other"}]}]}
        )
    with pytest.raises(ValidationError):
        ConnectCatalog.model_validate(
            {"platforms": [{"id": "ios", "apps": [app]}, {"id": "ios", "apps": [app]}]}
        )


def _config(platforms: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {"version": "1", "locales": ["en", "ru"], "platforms": platforms or {}, "svgLibrary": {}}


@pytest.fixture
def catalog() -> ConnectCatalog:
    return ConnectCatalog.model_validate(_catalog({"kind": "copy_link", "label": {"en": "Copy"}}))


class _Env:
    def __init__(
        self, session: AsyncSession, uow: UnitOfWork, publisher: RecordingEventPublisher, panel: Any
    ) -> None:
        self.repository = ConnectGuideRepository(session)
        self.panel = panel
        self.publisher = publisher
        self.uow = uow
        self.sync = GuidePanelSync(panel, self.repository, uow, FakeShopBranding())
        self.get = GetConnectGuideUseCase(self.repository, self.sync, uow)
        self.update = UpdateConnectGuideUseCase(self.repository, panel, self.sync, publisher, uow)
        self.push = PushConnectGuideUseCase(self.repository, self.sync, publisher, uow)
        self.reset = ResetConnectGuideUseCase(self.repository, self.sync, publisher, uow)


@pytest.fixture
async def env(session: AsyncSession, uow: UnitOfWork) -> _Env:
    panel = FakePanelSubpageConfigs(configs={DEFAULT_PANEL_CONFIG_UUID: ("Default", _config())})
    return _Env(session, uow, RecordingEventPublisher(), panel)


async def test_update_pushes_and_is_synced(env: _Env, catalog: ConnectCatalog) -> None:
    primary = await env.repository.get_or_create_primary()
    detail = await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
    )
    assert detail.panel_state == PanelState.SYNCED
    pushed = env.panel.configs[DEFAULT_PANEL_CONFIG_UUID][1]
    assert list(pushed["platforms"]) == ["ios"]
    assert detail.pushed_hash == platforms_hash(pushed)


async def test_push_carries_the_shop_branding(env: _Env, catalog: ConnectCatalog) -> None:
    sync = GuidePanelSync(
        env.panel,
        env.repository,
        env.uow,
        FakeShopBranding(PanelBrandingDto(title="My VPN", support_url="https://t.me/s")),
    )
    primary = await env.repository.get_or_create_primary()
    await sync.push(primary)
    branding = env.panel.configs[DEFAULT_PANEL_CONFIG_UUID][1]["brandingSettings"]
    assert branding["title"] == "My VPN"
    assert branding["supportUrl"] == "https://t.me/s"


async def test_update_saves_when_panel_down(env: _Env, catalog: ConnectCatalog) -> None:
    primary = await env.repository.get_or_create_primary()
    env.panel.unreachable = True
    detail = await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
    )
    assert detail.panel_state == PanelState.UNREACHABLE
    saved = await env.repository.get_by_id(primary.id)
    assert saved.catalog == catalog
    assert saved.pushed_hash == primary.pushed_hash


async def test_update_primary_rename_refused(env: _Env, catalog: ConnectCatalog) -> None:
    primary = await env.repository.get_or_create_primary()
    with pytest.raises(ConflictError) as raised:
        await env.update(
            OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Other", catalog=catalog)
        )
    assert raised.value.code == ErrorCode.CONNECT_GUIDE_PRIMARY_LOCKED


@pytest.mark.parametrize("name", ["Taken", "Default"])
async def test_update_name_taken(env: _Env, catalog: ConnectCatalog, name: str) -> None:
    await env.repository.create("Taken", uuid4(), None, None)
    guide = await env.repository.create("Mine", uuid4(), None, None)
    with pytest.raises(ConflictError) as raised:
        await env.update(
            OWNER, UpdateConnectGuideDto(guide_id=guide.id, name=name, catalog=catalog)
        )
    assert raised.value.code == ErrorCode.CONNECT_GUIDE_NAME_TAKEN


async def test_update_refuses_a_name_another_panel_config_has(
    env: _Env, catalog: ConnectCatalog
) -> None:
    env.panel.configs[uuid4()] = ("Premium", _config())
    guide = await env.repository.create("Mine", uuid4(), None, None)
    with pytest.raises(ConflictError) as raised:
        await env.update(
            OWNER, UpdateConnectGuideDto(guide_id=guide.id, name="Premium", catalog=catalog)
        )
    assert raised.value.code == ErrorCode.CONNECT_GUIDE_NAME_TAKEN
    assert (await env.repository.get_by_id(guide.id)).name == "Mine"


async def test_update_renames_to_its_own_panel_config_name(
    env: _Env, catalog: ConnectCatalog
) -> None:
    uuid = uuid4()
    env.panel.configs[uuid] = ("Premium", _config())
    guide = await env.repository.create("Mine", uuid, None, None)
    detail = await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=guide.id, name="Premium", catalog=catalog)
    )
    assert detail.name == "Premium"


async def test_update_keeps_own_name(env: _Env, catalog: ConnectCatalog) -> None:
    uuid = uuid4()
    env.panel.configs[uuid] = ("Mine", _config())
    guide = await env.repository.create("Mine", uuid, None, None)
    detail = await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=guide.id, name="Mine", catalog=catalog)
    )
    assert detail.panel_state == PanelState.SYNCED


async def test_update_name_taken_during_the_panel_call(env: _Env, catalog: ConnectCatalog) -> None:
    guide = await env.repository.create("Mine", uuid4(), None, None)
    list_configs = env.panel.list_configs

    async def racing_list_configs() -> Any:
        await env.repository.create("Late", uuid4(), None, None)
        return await list_configs()

    env.panel.list_configs = racing_list_configs
    with pytest.raises(ConflictError) as raised:
        await env.update(
            OWNER, UpdateConnectGuideDto(guide_id=guide.id, name="Late", catalog=catalog)
        )
    assert raised.value.code == ErrorCode.CONNECT_GUIDE_NAME_TAKEN


@pytest.mark.parametrize("action", ["update", "reset"])
async def test_save_without_push_permission_leaves_the_panel(
    env: _Env, catalog: ConnectCatalog, action: str
) -> None:
    primary = await env.repository.get_or_create_primary()
    actor = UserDto(name="owner", role=Role.OWNER, permission_revokes=["CONNECT_GUIDE_PUSH"])
    before = env.panel.configs[DEFAULT_PANEL_CONFIG_UUID]
    if action == "update":
        detail = await env.update(
            actor, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
        )
        assert detail.catalog == catalog
    else:
        detail = await env.reset(actor, primary.id)
    assert env.panel.configs[DEFAULT_PANEL_CONFIG_UUID] == before
    assert detail.panel_state == PanelState.CHANGED_IN_PANEL


async def test_state_table(env: _Env, catalog: ConnectCatalog) -> None:
    primary = await env.repository.get_or_create_primary()
    # never pushed: the panel holds what the shop never wrote here (an upgraded shop's own Default)
    assert (await env.get(OWNER, primary.id)).panel_state == PanelState.CHANGED_IN_PANEL

    await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
    )
    assert (await env.get(OWNER, primary.id)).panel_state == PanelState.SYNCED

    synced = env.panel.configs[DEFAULT_PANEL_CONFIG_UUID]
    # saved here, the panel still holds what was pushed before
    env.panel.configs[DEFAULT_PANEL_CONFIG_UUID] = ("Default", _config())
    await env.repository.set_pushed_hash(primary.id, platforms_hash(_config()))
    assert (await env.get(OWNER, primary.id)).panel_state == PanelState.NOT_PUSHED

    env.panel.configs[DEFAULT_PANEL_CONFIG_UUID] = ("Default", _config({"ios": {"apps": []}}))
    assert (await env.get(OWNER, primary.id)).panel_state == PanelState.CHANGED_IN_PANEL

    del env.panel.configs[DEFAULT_PANEL_CONFIG_UUID]
    assert (await env.get(OWNER, primary.id)).panel_state == PanelState.MISSING

    env.panel.configs[DEFAULT_PANEL_CONFIG_UUID] = synced
    env.panel.unreachable = True
    assert (await env.get(OWNER, primary.id)).panel_state == PanelState.UNREACHABLE


async def test_push_surfaces_panel_refusal(env: _Env) -> None:
    primary = await env.repository.get_or_create_primary()
    env.panel.fail_with = RemnawaveApiError(400, ApiErrorResponse(message="bad"))
    with pytest.raises(RemnawaveApiError):
        await env.push(OWNER, primary.id)
    assert not env.publisher.events


async def test_reset_returns_builtin_and_pushes(env: _Env, catalog: ConnectCatalog) -> None:
    primary = await env.repository.get_or_create_primary()
    await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
    )
    detail = await env.reset(OWNER, primary.id)
    assert detail.is_builtin
    assert detail.panel_state == PanelState.SYNCED
    expected = to_panel_config(_config(), DEFAULT_CATALOG)
    assert env.panel.configs[DEFAULT_PANEL_CONFIG_UUID][1]["platforms"] == expected["platforms"]


async def test_update_saves_when_panel_refuses_the_write(
    env: _Env, catalog: ConnectCatalog
) -> None:
    primary = await env.repository.get_or_create_primary()
    await env.repository.set_pushed_hash(
        primary.id, platforms_hash(env.panel.configs[DEFAULT_PANEL_CONFIG_UUID][1])
    )
    env.panel.fail_on = "save_config"
    env.panel.fail_with = RemnawaveApiError(400, ApiErrorResponse(message="bad"))
    detail = await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
    )
    assert detail.panel_state == PanelState.NOT_PUSHED
    assert (await env.repository.get_by_id(primary.id)).catalog == catalog


async def test_reset_saves_when_panel_down(env: _Env) -> None:
    primary = await env.repository.get_or_create_primary()
    env.panel.unreachable = True
    detail = await env.reset(OWNER, primary.id)
    assert detail.is_builtin
    assert detail.panel_state == PanelState.UNREACHABLE


async def test_update_publishes_event(env: _Env, catalog: ConnectCatalog) -> None:
    primary = await env.repository.get_or_create_primary()
    await env.update(
        OWNER, UpdateConnectGuideDto(guide_id=primary.id, name="Default", catalog=catalog)
    )
    event = env.publisher.events[0]
    assert (event.action, event.guide_id) == ("update", primary.id)


async def test_public_view_follows_the_switch(session: AsyncSession, uow: UnitOfWork) -> None:
    repository = ConnectGuideRepository(session)
    public = GetPublicConnectGuideUseCase(repository, FakePanelSubpageConfigs(), uow)
    assert await public.execute(None) == DEFAULT_CATALOG
    await repository.save_settings(False)
    assert (await public.execute(None)).platforms == []


@pytest.mark.parametrize(
    ("template", "sent", "expected"),
    [
        ("happ://add/{{SUBSCRIPTION_LINK}}", "component", "raw"),
        ("clash://install-config?url={{SUBSCRIPTION_LINK}}", "raw", "component"),
        ("x://y?a=1&url={{SUBSCRIPTION_LINK}}", None, "component"),
    ],
)
def test_deep_link_encoding_comes_from_the_template(
    template: str, sent: Optional[str], expected: str
) -> None:
    payload = {"kind": "deep_link", "label": {"en": "Add"}, "template": template}
    if sent is not None:
        payload["encode"] = sent
    assert DeepLinkButton.model_validate(payload).encode == expected
