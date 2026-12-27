import pytest

from app.core.enums import ButtonLinkType, DialogFlow, Locale
from app.modules.dialogs import catalog
from app.modules.dialogs.dto import DialogButtonInputDto
from app.modules.dialogs.repository import DialogRepository
from app.modules.dialogs.seed import ensure_dialogs_seeded, upsert_seed_window


@pytest.fixture(autouse=True)
def _catalog():
    catalog._reset_for_tests()
    catalog.register_window(
        catalog.CatalogWindow(
            key="menu.main",
            flow=DialogFlow.MENU,
            text_keys=("msg-main-menu",),
            banner_name="menu",
            buttons=(
                catalog.CatalogButton(
                    key="sub",
                    text_key="btn-menu.subscription",
                    link_type=ButtonLinkType.NAVIGATE,
                    target_window_key="subscription.main",
                ),
            ),
        )
    )
    yield
    catalog._reset_for_tests()


async def test_seed_is_idempotent(
    dialog_repository: DialogRepository, translation_repository, settings_repository
) -> None:
    # the shared dev database may have 'en' active already
    if Locale.EN not in await translation_repository.list_active_locales():
        await translation_repository.add_active_locale(Locale.EN)
    await ensure_dialogs_seeded(dialog_repository, translation_repository)
    await ensure_dialogs_seeded(dialog_repository, translation_repository)

    windows = await dialog_repository.list_all()
    assert [w.key for w in windows] == ["menu.main"]
    assert len(windows[0].buttons) == 1
    # message "btn-menu", attribute "subscription": a dotted message id isn't valid Fluent
    assert await translation_repository.get(Locale.EN, "btn-menu", "subscription") is not None
    assert await translation_repository.get(Locale.EN, "btn-menu.subscription", "") is None


async def test_seed_orders_windows_the_way_the_catalog_registers_them(
    dialog_repository: DialogRepository, translation_repository, settings_repository
) -> None:
    # Both keys sort the other way round alphabetically, so a list that comes back
    # in flow order can only have come from the seeded positions.
    catalog._reset_for_tests()
    for key in ("menu.main", "menu.devices"):
        catalog.register_window(
            catalog.CatalogWindow(
                key=key, flow=DialogFlow.MENU, text_keys=("msg-main-menu",), banner_name=None
            )
        )

    await ensure_dialogs_seeded(dialog_repository, translation_repository)

    assert [w.key for w in await dialog_repository.list_all()] == ["menu.main", "menu.devices"]


async def test_seed_removes_the_shadow_row_an_older_seed_left(
    dialog_repository: DialogRepository, translation_repository, settings_repository
) -> None:
    # An earlier seed stored the dotted key as its own message id. That row wins
    # the joined-key lookup the editor builds, so button labels render blank.
    if Locale.EN not in await translation_repository.list_active_locales():
        await translation_repository.add_active_locale(Locale.EN)
    await translation_repository.seed_missing(Locale.EN, "btn-menu.subscription", "", "")

    await ensure_dialogs_seeded(dialog_repository, translation_repository)

    assert await translation_repository.get(Locale.EN, "btn-menu.subscription", "") is None


async def test_seed_keeps_an_edited_shadow_row(
    dialog_repository: DialogRepository, translation_repository, settings_repository
) -> None:
    # same row shape, but someone typed into it, so it stays
    if Locale.EN not in await translation_repository.list_active_locales():
        await translation_repository.add_active_locale(Locale.EN)
    await translation_repository.seed_missing(
        Locale.EN, "btn-menu.subscription", "", "Typed by hand"
    )

    await ensure_dialogs_seeded(dialog_repository, translation_repository)

    kept = await translation_repository.get(Locale.EN, "btn-menu.subscription", "")
    assert kept is not None
    assert kept.value == "Typed by hand"


def _button(key: str, row: int, *, hidden: bool = False) -> catalog.CatalogButton:
    return catalog.CatalogButton(
        key=key,
        text_key=f"btn-menu.{key}",
        link_type=ButtonLinkType.NAVIGATE,
        target_window_key="menu.main",
        row=row,
        hidden=hidden,
    )


def _snapshot(*buttons: catalog.CatalogButton) -> dict:
    catalog._reset_for_tests()
    catalog.register_window(
        catalog.CatalogWindow(
            key="menu.main",
            flow=DialogFlow.MENU,
            text_keys=("msg-main-menu",),
            banner_name=None,
            buttons=buttons,
        )
    )
    return catalog.window_snapshot("menu.main")


async def _seed(repository: DialogRepository, snapshot: dict) -> None:
    await upsert_seed_window(repository, "menu.main", DialogFlow.MENU, None, snapshot)


async def _layout(repository: DialogRepository) -> dict[str, tuple[int, bool]]:
    window = await repository.get_by_key_or_raise("menu.main")
    return {button.text_key: (button.row, button.is_hidden) for button in window.buttons}


async def _move_first_button(repository: DialogRepository, row: int) -> None:
    button = (await repository.get_by_key_or_raise("menu.main")).buttons[0]
    await repository.replace_buttons(
        "menu.main",
        [
            DialogButtonInputDto(
                row=row,
                column=0,
                text_key=button.text_key,
                link_type=button.link_type,
                target_window_key=button.target_window_key,
            )
        ],
    )


async def test_a_new_hidden_button_joins_an_edited_layout(
    dialog_repository: DialogRepository,
) -> None:
    await _seed(dialog_repository, _snapshot(_button("sub", 0)))
    await _move_first_button(dialog_repository, 3)
    updated = _snapshot(_button("sub", 0), _button("shown", 1), _button("extra", 2, hidden=True))

    await _seed(dialog_repository, updated)

    # a new visible button would change the admin's menu, so only the hidden one is added
    expected = {"btn-menu.sub": (3, False), "btn-menu.extra": (4, True)}
    assert await _layout(dialog_repository) == expected
    await _seed(dialog_repository, updated)
    assert await _layout(dialog_repository) == expected


async def test_a_removed_hidden_button_does_not_come_back(
    dialog_repository: DialogRepository,
) -> None:
    updated = _snapshot(_button("sub", 0), _button("extra", 1, hidden=True))
    await _seed(dialog_repository, updated)
    await _move_first_button(dialog_repository, 3)

    await _seed(dialog_repository, updated)

    assert len(await _layout(dialog_repository)) == 1


async def test_an_untouched_layout_takes_the_hidden_button_hidden(
    dialog_repository: DialogRepository,
) -> None:
    await _seed(dialog_repository, _snapshot(_button("sub", 0)))

    await _seed(dialog_repository, _snapshot(_button("sub", 0), _button("extra", 1, hidden=True)))

    assert await _layout(dialog_repository) == {
        "btn-menu.sub": (0, False),
        "btn-menu.extra": (1, True),
    }
