import html
import re
import string
from collections.abc import Callable, Mapping
from typing import Final
from urllib.parse import quote

from app.core.utils.telegram_text import PREMIUM_EMOJI_RE, premium_emoji_html

VARIABLE_RE: Final[re.Pattern[str]] = re.compile(r"\{\s*\$([a-z_]+)\s*\}")
BROADCAST_VARIABLES: Final[frozenset[str]] = frozenset(
    {
        "name",
        "username",
        "plan",
        "expire_date",
        "days_left",
        "bonus_days",
        "points",
        "promocode",
        "referral_link",
    }
)
CHANNEL_VARIABLES: Final[frozenset[str]] = frozenset({"promocode"})
EMPTY_VALUE: Final[str] = "—"
# the longest a variable renders to: a text is checked against Telegram's limit with
# every variable at this length, and a longer value is cut to it when sent
VARIABLE_MAX_LENGTHS: Final[Mapping[str, int]] = {
    "name": 64,
    "username": 33,
    "plan": 64,
    "expire_date": 10,
    "days_left": 6,
    "bonus_days": 6,
    "points": 13,
    "promocode": 64,
    # Telegram gets the bot's: t.me/ + a 32-character username + ?start=ref_ + a 16-character code
    "referral_link": 72,
}
# a cut link no longer opens: never cut, and an email may put one in href
URL_VARIABLES: Final[frozenset[str]] = frozenset({"referral_link"})
_CUT_MARK: Final[str] = "…"
# numeric entities: Telegram leaves some backslash escapes visible in Markdown
_MARKDOWN_ESCAPES: Final[dict[int, str]] = str.maketrans(
    {char: f"&#{ord(char)};" for char in string.punctuation}
)
# what looks like code may be parsed as text (in a table cell, after a backslash), so a raw
# value there can't hold what a link, an image or a tag is made of
_MARKDOWN_CODE_STRIPPED: Final[dict[int, None]] = dict.fromkeys(map(ord, "`|[]<>"))
# where Telegram doesn't decode entities: code (an unclosed fence runs to the end), then
# a link's address, up to its title or closing parenthesis
_ADDRESS_CHAR: Final[str] = r"[^()\s{]|\{\s*\$[a-z_]+\s*\}|\{(?!\s*\$)"
_MARKDOWN_RAW_RE: Final[re.Pattern[str]] = re.compile(
    r"(?P<code>```.*?```|~~~.*?~~~|^ {0,3}(?:```|~~~).*|``[^\n]*?``|`[^`\n]*`)"
    rf"|\]\([ \t]*(?:{_ADDRESS_CHAR}|\((?:{_ADDRESS_CHAR})*\))*",
    re.DOTALL | re.MULTILINE,
)


def used_variables(text: str) -> set[str]:
    return set(VARIABLE_RE.findall(text))


def longest_text(text: str) -> str:
    """The text with every variable at its longest, for the length check."""
    return VARIABLE_RE.sub(
        lambda m: "x" * VARIABLE_MAX_LENGTHS.get(m.group(1), len(EMPTY_VALUE)), text
    )


def _fit(name: str, value: str) -> str:
    limit = VARIABLE_MAX_LENGTHS.get(name)
    if limit is None or len(value) <= limit or name in URL_VARIABLES:
        return value
    return value[: limit - len(_CUT_MARK)] + _CUT_MARK


def render_text(text: str, values: Mapping[str, str]) -> str:
    rendered = premium_emoji_html(text)
    return VARIABLE_RE.sub(
        lambda m: html.escape(_fit(m.group(1), values.get(m.group(1)) or EMPTY_VALUE)), rendered
    )


def _markdown_text(value: str) -> str:
    return value.translate(_MARKDOWN_ESCAPES)


def _markdown_code(value: str) -> str:
    return value.translate(_MARKDOWN_CODE_STRIPPED)


def _markdown_address(value: str) -> str:
    return quote(value, safe="")


def render_markdown(text: str, values: Mapping[str, str]) -> str:
    def fill(part: str, escape: Callable[[str], str]) -> str:
        def value(match: re.Match[str]) -> str:
            name = match.group(1)
            # one line: a line break in a name would start a heading or a list
            line = " ".join((values.get(name) or "").split())
            fitted = _fit(name, line or EMPTY_VALUE)
            # the shop's own link: an entity or a quoted character would break it
            return fitted if name in URL_VARIABLES else escape(fitted)

        return VARIABLE_RE.sub(value, part)

    source = PREMIUM_EMOJI_RE.sub(r"![\1](tg://emoji?id=\2)", text)
    parts: list[str] = []
    end = 0
    for raw in _MARKDOWN_RAW_RE.finditer(source):
        parts.append(fill(source[end : raw.start()], _markdown_text))
        parts.append(fill(raw.group(), _markdown_code if raw["code"] else _markdown_address))
        end = raw.end()
    parts.append(fill(source[end:], _markdown_text))
    return "".join(parts)
