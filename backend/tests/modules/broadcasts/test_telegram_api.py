from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.enums import BroadcastMediaType, BroadcastTextFormat
from app.core.telegram_api import BotApiError
from app.modules.broadcasts.telegram_api import (
    OutgoingMedia,
    RenderedMessage,
    SendOutcome,
    delete_telegram_message,
    send_broadcast_message,
)
from tests.core.utils.mp4_files import mp4, tkhd
from tests.modules.broadcasts.factories import (
    BotRequest,
    MockTelegram,
    message_result,
)

_TOKEN = "123:abc"


def _reply(status: int, body: object) -> Any:
    return lambda method: httpx.Response(status, json=body)


@pytest.mark.parametrize(
    "text_format,method",
    [
        (BroadcastTextFormat.HTML, "sendMessage"),
        (BroadcastTextFormat.MARKDOWN, "sendRichMessage"),
    ],
)
@pytest.mark.parametrize(
    "status,body,outcome",
    [
        (200, {"ok": True, "result": message_result(5)}, SendOutcome.SENT),
        (
            403,
            {"ok": False, "description": "Forbidden: bot was blocked by the user"},
            SendOutcome.BLOCKED,
        ),
        (400, {"ok": False, "description": "Bad Request: chat not found"}, SendOutcome.BLOCKED),
        (400, {"ok": False, "description": "Bad Request: message is too long"}, SendOutcome.FAILED),
        (
            429,
            {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 3}},
            SendOutcome.RETRY,
        ),
        (502, {"ok": False, "description": "Bad Gateway"}, SendOutcome.RETRY),
        (401, {"ok": False, "description": "Unauthorized"}, SendOutcome.UNAUTHORIZED),
    ],
)
async def test_send_text_outcomes(
    status: int, body: dict, outcome: SendOutcome, text_format: BroadcastTextFormat, method: str
) -> None:
    telegram = MockTelegram(_reply(status, body))

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(
            bot, 42, RenderedMessage(text="<b>x</b>", text_format=text_format), None
        )

    assert result.outcome is outcome
    [sent] = telegram.requests
    assert (sent.method, sent.params["chat_id"]) == (method, 42)
    if text_format is BroadcastTextFormat.HTML:
        assert sent.params["parse_mode"] == "HTML"
        assert sent.params["link_preview_options"] == {"is_disabled": True}
    if status == 429:
        assert result.retry_after == 3


async def test_network_error_is_retry() -> None:
    def _down(request: BotRequest) -> httpx.Response:
        raise BotApiError("sendMessage: ServerTimeoutError")

    async with MockTelegram(_down).open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, RenderedMessage(text="x"), None)

    assert result.outcome is SendOutcome.RETRY


@pytest.mark.parametrize(
    "status,body",
    [
        (200, ["not", "a", "dict"]),
        (429, {"ok": False, "parameters": {"retry_after": "soon"}}),
        (429, {"ok": False, "parameters": "nope"}),
    ],
)
async def test_malformed_response_is_retry(status: int, body: object) -> None:
    async with MockTelegram(_reply(status, body)).open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, RenderedMessage(text="x"), None)
        deleted = await delete_telegram_message(bot, 1, 2)

    assert result.outcome is SendOutcome.RETRY
    # an unreadable flood wait is an ordinary failed attempt
    assert result.retry_after is None
    assert deleted.outcome is SendOutcome.RETRY


async def test_first_photo_upload_returns_file_id(tmp_path: Path) -> None:
    file = tmp_path / "1.jpg"
    file.write_bytes(b"jpeg")
    photo = [
        {"file_id": "small", "file_unique_id": "s", "width": 1, "height": 1},
        {"file_id": "big", "file_unique_id": "b", "width": 2, "height": 2},
    ]
    telegram = MockTelegram(_reply(200, {"ok": True, "result": message_result(9, photo=photo)}))
    media = OutgoingMedia(
        media_type=BroadcastMediaType.PHOTO, file_id=None, path=file, content_type="image/jpeg"
    )

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(
            bot, 1, RenderedMessage(text="cap", reply_markup={"inline_keyboard": []}), media
        )

    assert (result.outcome, result.message_id, result.file_id) == (SendOutcome.SENT, 9, "big")
    [sent] = telegram.requests
    assert sent.method == "sendPhoto" and sent.params["photo"] == file


async def test_first_video_upload_carries_its_size(tmp_path: Path) -> None:
    file = tmp_path / "1.mp4"
    file.write_bytes(mp4(tkhd(3840, 2160)))
    video = {"file_id": "F", "file_unique_id": "u", "width": 3840, "height": 2160, "duration": 24}
    telegram = MockTelegram(_reply(200, {"ok": True, "result": message_result(1, video=video)}))
    media = OutgoingMedia(
        media_type=BroadcastMediaType.VIDEO, file_id=None, path=file, content_type="video/mp4"
    )

    async with telegram.open(_TOKEN, None) as bot:
        await send_broadcast_message(bot, 1, RenderedMessage(text="c"), media)

    [sent] = telegram.requests
    assert (sent.params["width"], sent.params["height"], sent.params["duration"]) == (
        3840,
        2160,
        24,
    )


async def test_a_missing_media_file_is_not_a_network_failure(tmp_path: Path) -> None:
    media = OutgoingMedia(
        media_type=BroadcastMediaType.PHOTO,
        file_id=None,
        path=tmp_path / "gone.jpg",
        content_type="image/jpeg",
    )

    async with MockTelegram(_reply(200, {})).open(_TOKEN, None) as bot:
        with pytest.raises(FileNotFoundError):
            await send_broadcast_message(bot, 1, RenderedMessage(text="cap"), media)


async def test_send_by_file_id_reuses_the_upload() -> None:
    video = {"file_id": "F", "file_unique_id": "u", "width": 1, "height": 1, "duration": 1}
    telegram = MockTelegram(_reply(200, {"ok": True, "result": message_result(1, video=video)}))
    media = OutgoingMedia(
        media_type=BroadcastMediaType.VIDEO, file_id="F", path=None, content_type=None
    )

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, RenderedMessage(text="c"), media)

    assert (result.outcome, result.file_id) == (SendOutcome.SENT, "F")
    [sent] = telegram.requests
    assert sent.method == "sendVideo"
    assert (sent.params["video"], sent.params["caption"]) == ("F", "c")


async def test_delete_message() -> None:
    telegram = MockTelegram(_reply(200, {"ok": True, "result": True}))

    async with telegram.open(_TOKEN, None) as bot:
        assert (await delete_telegram_message(bot, 1, 2)).outcome is SendOutcome.SENT

    [sent] = telegram.requests
    assert sent.method == "deleteMessage"
    assert (sent.params["chat_id"], sent.params["message_id"]) == (1, 2)


def _markdown(text: str) -> RenderedMessage:
    return RenderedMessage(
        text=text,
        text_format=BroadcastTextFormat.MARKDOWN,
        reply_markup={"inline_keyboard": []},
    )


def _rich_result(block: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "result": message_result(9, rich_message={"blocks": [block]})}


async def test_rich_text() -> None:
    telegram = MockTelegram(_reply(200, {"ok": True, "result": message_result(9)}))

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, _markdown("# Hi"), None)

    assert (result.outcome, result.message_id) == (SendOutcome.SENT, 9)
    [sent] = telegram.requests
    assert sent.method == "sendRichMessage"
    assert sent.params == {
        "chat_id": 1,
        "rich_message": {"markdown": "# Hi"},
        "reply_markup": {"inline_keyboard": []},
    }


_RICH_MEDIA: Any = pytest.mark.parametrize(
    "media_type,link,block",
    [
        (
            BroadcastMediaType.PHOTO,
            "tg://photo?id=media",
            {"type": "photo", "photo": [{"file_id": "small"}, {"file_id": "F"}]},
        ),
        (
            BroadcastMediaType.VIDEO,
            "tg://video?id=media",
            {"type": "video", "video": {"thumbnail": {"file_id": "thumb"}, "file_id": "F"}},
        ),
        # a GIF has no link kind of its own
        (
            BroadcastMediaType.ANIMATION,
            "tg://video?id=media",
            {"type": "animation", "animation": {"file_id": "F"}},
        ),
        (
            BroadcastMediaType.DOCUMENT,
            "tg://document?id=media",
            {"type": "document", "document": {"file_id": "F"}},
        ),
    ],
)


@_RICH_MEDIA
async def test_rich_media_upload(
    tmp_path: Path, media_type: BroadcastMediaType, link: str, block: dict[str, Any]
) -> None:
    file = tmp_path / "1.bin"
    file.write_bytes(b"data")
    telegram = MockTelegram(_reply(200, _rich_result(block)))
    media = OutgoingMedia(media_type=media_type, file_id=None, path=file, content_type=None)

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, _markdown("# Hi"), media)

    assert (result.outcome, result.file_id) == (SendOutcome.SENT, "F")
    [sent] = telegram.requests
    assert sent.method == "sendRichMessage"
    assert sent.params["media_file"] == file
    assert sent.params["rich_message"] == {
        "markdown": f"![]({link})\n\n# Hi",
        "media": [
            {
                "id": "media",
                "media": {"type": media_type.lower(), "media": "attach://media_file"},
            }
        ],
    }


@_RICH_MEDIA
async def test_rich_media_by_file_id(
    media_type: BroadcastMediaType, link: str, block: dict[str, Any]
) -> None:
    telegram = MockTelegram(_reply(200, _rich_result(block)))
    media = OutgoingMedia(media_type=media_type, file_id="F", path=None, content_type=None)

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, _markdown(""), media)

    assert (result.outcome, result.file_id) == (SendOutcome.SENT, "F")
    [sent] = telegram.requests
    assert "media_file" not in sent.params
    # media without text
    assert sent.params["rich_message"]["markdown"] == f"![]({link})"
    [item] = sent.params["rich_message"]["media"]
    assert item["media"] == {"type": media_type.lower(), "media": "F"}


async def test_rich_video_upload_carries_its_size(tmp_path: Path) -> None:
    file = tmp_path / "1.mp4"
    file.write_bytes(mp4(tkhd(3840, 2160)))
    telegram = MockTelegram(_reply(200, _rich_result({"type": "video", "video": {"file_id": "F"}})))
    media = OutgoingMedia(
        media_type=BroadcastMediaType.VIDEO, file_id=None, path=file, content_type="video/mp4"
    )

    async with telegram.open(_TOKEN, None) as bot:
        await send_broadcast_message(bot, 1, _markdown("x"), media)

    [sent] = telegram.requests
    video = sent.params["rich_message"]["media"][0]["media"]
    assert (video["width"], video["height"], video["duration"]) == (3840, 2160, 24)


async def test_rich_media_sent_without_a_known_block_is_still_sent() -> None:
    telegram = MockTelegram(_reply(200, {"ok": True, "result": message_result(9)}))
    media = OutgoingMedia(
        media_type=BroadcastMediaType.PHOTO, file_id="F", path=None, content_type=None
    )

    async with telegram.open(_TOKEN, None) as bot:
        result = await send_broadcast_message(bot, 1, _markdown("x"), media)

    # an exception here would send the recipient the same message again
    assert (result.outcome, result.message_id) == (SendOutcome.SENT, 9)
    assert result.file_id is None
