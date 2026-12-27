import pytest

from app.modules.broadcasts.content import render_markdown, render_text, used_variables


def test_used_variables_accepts_spacing_variants() -> None:
    text = "Hi { $name }, {$plan} and {  $days_left  }"
    assert used_variables(text) == {"name", "plan", "days_left"}


def test_render_escapes_values_and_keeps_markup() -> None:
    result = render_text("<b>Hi { $name }</b>", {"name": "<b>Bob & Co"})
    assert result == "<b>Hi &lt;b&gt;Bob &amp; Co</b>"


def test_render_unknown_value_becomes_dash() -> None:
    assert render_text("{ $plan }", {}) == "—"


def test_render_converts_premium_emoji() -> None:
    assert render_text("[🔥](emoji:42) go", {}) == '<tg-emoji emoji-id="42">🔥</tg-emoji> go'


def test_render_escapes_emoji_like_names() -> None:
    result = render_text("{ $name }", {"name": "[🔥](emoji:1)"})
    assert result == "[🔥](emoji:1)"


def test_a_long_value_is_cut_to_its_reserved_length() -> None:
    out = render_text("Hi { $name }", {"name": "a" * 200})

    assert out == "Hi " + "a" * 63 + "…"


def test_a_link_is_never_cut() -> None:
    link = "https://cabinet.example/" + "x" * 300
    assert render_text("{ $referral_link }", {"referral_link": link}) == link


def test_markdown_value_is_shown_literally() -> None:
    out = render_markdown("Hi { $name }", {"name": "a*b_[x](u)<b>"})
    assert out == "Hi a&#42;b&#95;&#91;x&#93;&#40;u&#41;&#60;b&#62;"


def test_markdown_value_stays_on_one_line() -> None:
    assert render_markdown("{ $name }", {"name": "a\n\n# b"}) == "a &#35; b"


def test_markdown_value_in_code_is_raw() -> None:
    values = {"promocode": "NEW_`YEAR"}
    assert render_markdown("`{ $promocode }`", values) == "`NEW_YEAR`"
    assert render_markdown("```\n{ $promocode }\n```", values) == "```\nNEW_YEAR\n```"


def test_markdown_link_target_is_raw() -> None:
    link = "https://t.me/my_bot?start=ref_a_b"
    assert render_markdown("[go]({ $referral_link })", {"referral_link": link}) == f"[go]({link})"


def test_markdown_other_value_in_a_link_target_is_quoted() -> None:
    out = render_markdown("[go](https://e.com/{ $name })", {"name": "a) b"})
    assert out == "[go](https://e.com/a%29%20b)"


def test_markdown_premium_emoji() -> None:
    assert render_markdown("[🔥](emoji:42)", {}) == "![🔥](tg://emoji?id=42)"


def test_markdown_unknown_value_becomes_dash() -> None:
    assert render_markdown("{ $plan }", {}) == "—"


def test_markdown_long_value_is_cut_before_escaping() -> None:
    assert render_markdown("{ $name }", {"name": "_" * 200}) == "&#95;" * 63 + "…"


@pytest.mark.parametrize("text", ["| `{ $name }` | K |", "\\`{ $name }\\`", "<p>`{ $name }`</p>"])
def test_markdown_name_in_code_cannot_bring_markup(text: str) -> None:
    # a table splits its cells before code is looked for, so "code" may turn out to be plain text
    out = render_markdown(text, {"name": 'a | [x](http://evil.io) <a href="http://evil.io">'})
    assert 'a  x(http://evil.io) a href="http://evil.io"' in out


@pytest.mark.parametrize("text", ["``{ $promocode }``", "~~~\n{ $promocode }\n~~~"])
def test_markdown_value_in_other_code_forms_is_raw(text: str) -> None:
    assert render_markdown(text, {"promocode": "A_B-1"}) == text.replace("{ $promocode }", "A_B-1")


@pytest.mark.parametrize(
    "text", ["{ $referral_link }", '[a]({ $referral_link } "t")', "[a](<{ $referral_link }>)"]
)
def test_markdown_shop_link_is_raw_everywhere(text: str) -> None:
    link = "https://t.me/my_bot?start=ref_a_b"
    out = render_markdown(text, {"referral_link": link})
    assert out == text.replace("{ $referral_link }", link)


@pytest.mark.parametrize(
    "text",
    [
        '[go](https://e.com/?c={ $name } "Sale")',
        "[go](https://e.com/(a)?c={ $name })",
        "[go]( https://e.com/?c={ $name } )",
    ],
)
def test_markdown_value_in_any_link_address_is_quoted(text: str) -> None:
    out = render_markdown(text, {"name": "A-B) c"})
    assert out == text.replace("{ $name }", "A-B%29%20c")


def test_markdown_value_in_a_link_title_is_escaped() -> None:
    out = render_markdown('[go](https://e.com "{ $name }")', {"name": 'a" b'})
    assert out == '[go](https://e.com "a&#34; b")'


def test_markdown_value_in_an_unclosed_fence_is_raw() -> None:
    out = render_markdown("{ $name }\n```\n{ $name }", {"name": "A-B"})
    assert out == "A&#45;B\n```\nA-B"
