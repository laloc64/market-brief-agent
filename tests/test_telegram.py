"""Reports in Telegram's HTML: readable on a phone, with every figure as it was."""

import re
from html import unescape
from html.parser import HTMLParser

import pytest
from conftest import NOW

from market_brief.db import ReadOnlyStore
from market_brief.offline import build_offline_report
from market_brief.telegram import Html, to_html
from market_brief.tools import Toolbox
from market_brief.verify import verify_figures

FUNDING = """\
| Asset | Exchange | Current | 24h average | 24h min to max |
|---|---|---|---|---|
| BTC | Binance | -0.07% | 3.12% | -0.07% to 9.21% |
| ETH | Binance | 9.55% | 2.53% | -1.70% to 10.38% |
| BTC | OKX | -0.73% | n/a | -0.95% to 5.55% |
"""


class Checker(HTMLParser):
    """Reads a message as Telegram does: only known tags, well nested, and nothing unescaped."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.open, self.text = [], ""

    def handle_starttag(self, tag, attrs):
        assert tag in ("b", "i") and not attrs and tag not in self.open
        self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open.pop() == tag

    def handle_data(self, data):
        assert not set("<>&") & set(data)
        self.text += data

    def handle_entityref(self, name):
        assert name in ("lt", "gt", "amp")
        self.text += unescape(f"&{name};")


def visible(message):
    """The text a person sees. Every line must be valid HTML by itself."""
    lines = []
    for line in message.split("\n"):
        checker = Checker()
        checker.feed(line)
        checker.close()
        assert checker.open == []
        lines.append(checker.text)
    return "\n".join(lines)


def convert(report):
    (message,) = to_html(report, 4000)
    assert isinstance(message, Html)
    visible(message)
    return message


def amounts(text):
    return sorted(re.findall(r"-?\$\d+(?:,\d{3})*|-?\d+\.\d+%", text))


@pytest.fixture
def offline(db_path):
    with ReadOnlyStore(db_path) as store:
        return build_offline_report(Toolbox(store, NOW), 24)


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("# Brief: today", "<b>Brief: today</b>"),
        ("### **Funding** now", "<b>Funding now</b>"),
        ("**BTC:** up", "<b>BTC:</b> up"),
        ("_Not advice._", "<i>Not advice.</i>"),
        ("an *odd* rate", "an <i>odd</i> rate"),
        ("***both***", "<b><i>both</i></b>"),
        ("_all **of** it_", "<i>all <b>of</b> it</i>"),
        ("- one\n  - two\n* three", "• one\n  • two\n• three"),
        ("- -5.08% is not 5.08%", "• -5.08% is not 5.08%"),
        ("a < b & c > d", "a &lt; b &amp; c &gt; d"),
        ("**<b>&amp;</b>**", "<b>&lt;b&gt;&amp;amp;&lt;/b&gt;</b>"),
        ("## R&D <x>", "<b>R&amp;D &lt;x&gt;</b>"),
        # What is not Markdown stays as it is.
        ("get_latest_snapshot and 5 * 3 * 2", "get_latest_snapshot and 5 * 3 * 2"),
        ("**never closed", "**never closed"),
        ("**a _b** c_", "<b>a _b</b> c_"),
    ],
)
def test_text_is_converted_and_escaped(markdown, expected):
    assert convert(markdown) == expected


def test_a_heading_stays_with_the_text_that_follows():
    report = "# Brief\n\n## Summary\n\nText.\n\nMore.\n\n## Funding\n\n" + FUNDING
    assert convert(report).startswith(
        "<b>Brief</b>\n\n<b>Summary</b>\nText.\n\nMore.\n\n<b>Funding</b>\nBTC · Binance: "
    )


def test_a_comparison_of_exchanges_is_grouped_by_asset():
    assert convert(FUNDING) == (
        "BTC · Binance: -0.07% (24h avg 3.12%, range -0.07% to 9.21%)\n"
        "BTC · OKX: -0.73% (24h avg n/a, range -0.95% to 5.55%)\n\n"
        "ETH · Binance: 9.55% (24h avg 2.53%, range -1.70% to 10.38%)"
    )


def test_a_table_with_one_column_for_each_asset_is_grouped_by_asset():
    table = (
        "| Exchange | BTC | ETH |\n|:--|--:|--:|\n| OKX | $1,756,661,799 | |\n| Bybit | $5 | $6 |"
    )
    assert convert(table) == (
        "BTC · OKX: $1,756,661,799\nBTC · Bybit: $5\n\nETH · OKX: —\nETH · Bybit: $6"
    )


def test_a_ranking_keeps_its_order():
    table = (
        "| Type | Asset | Short perpetual | Net APR |\n|---|---|---|---|\n"
        "| Spread | ETH | Binance | 7.49% |\n"
        "| Carry | SOL | Bybit | 2.11% |\n"
        "| Carry | ETH | Bybit | -0.21% |\n"
    )
    assert convert(table) == (
        "ETH · Spread: short perpetual Binance, net APR 7.49%\n"
        "SOL · Carry: short perpetual Bybit, net APR 2.11%\n"
        "ETH · Carry: short perpetual Bybit, net APR -0.21%"
    )


@pytest.mark.parametrize(
    ("header", "row", "expected"),
    [
        # Only the current value goes without a label.
        ("Asset | Exchange | Average | Max", "BTC | OKX | 1% | 2%", "BTC · OKX: avg 1%, max 2%"),
        ("Asset | Exchange | Open interest", "BTC | OKX | $5", "BTC · OKX: $5"),
        ("Asset | Exchange | Latest | Min", "BTC | OKX | 1% | 0%", "BTC · OKX: 1% (min 0%)"),
        # A different window is never left out.
        (
            "Asset | Exchange | APR | 24h average | 72h average | 72h max",
            "BTC | OKX | 1% | 2% | 3% | 4%",
            "BTC · OKX: 1% (24h avg 2%, 72h avg 3%, max 4%)",
        ),
        # Unknown tables keep every label.
        ("Asset | Binance | OKX", "BTC | 1% | 2%", "BTC: Binance 1%, OKX 2%"),
        ("Check | Result", "Hash chain | intact", "Hash chain: result intact"),
        ("**Asset** | A & B", r"**BTC** | <1% \| 2%", "<b>BTC</b>: A &amp; B &lt;1% | 2%"),
        ("Exchange", "OKX", "OKX"),
    ],
)
def test_rows_of_other_tables(header, row, expected):
    divider = "|".join("---" for _ in header.split(" | "))
    assert convert(f"| {header} |\n|{divider}|\n| {row} |") == expected


@pytest.mark.parametrize(
    "table",
    [
        "| BTC | 1% |",
        "| A | B |\n| 1 | 2 |",
        "| A | B |\n|---|---|\n| 1 |\n",
        "| A |\n|---|\n|1|2|",
    ],
)
def test_a_malformed_table_is_not_guessed(table):
    with pytest.raises(ValueError, match="table"):
        to_html(table, 4000)


def test_a_full_report_keeps_every_figure(offline):
    report, tool_results = offline
    original = verify_figures(report, tool_results)
    messages = to_html(report, 4000)
    converted = verify_figures("\n".join(messages), tool_results)
    assert converted == original
    assert original.total > 50 and not original.unverified
    text = "\n".join(visible(message) for message in messages)
    assert amounts(text) == amounts(report)
    assert not re.search(r"\*\*|^#|^\|", text, re.M)


@pytest.mark.parametrize("limit", [400, 500, 777, 1000, 2500, 4000])
def test_no_message_is_too_long_or_has_half_a_line(offline, limit):
    report, _ = offline
    whole = "\n".join(to_html(report, 1_000_000)).split("\n")
    messages = to_html(report, limit)
    assert all(0 < len(message) <= limit for message in messages)
    assert (len(messages) == 1) == (len("\n".join(whole)) <= limit)
    for message in messages:
        visible(message)
    lines = [line for message in messages for line in message.split("\n") if line]
    assert lines == [line for line in whole if line]


def test_messages_are_split_between_blocks_when_possible():
    rows = "\n".join(f"| {asset} | OKX | 1.5% |" for asset in ("BTC", "BTC", "ETH", "ETH"))
    report = f"Intro.\n\n## Funding\n| Asset | Exchange | APR |\n|---|---|---|\n{rows}\n"
    assert to_html(report, 60) == [
        "Intro.\n\n<b>Funding</b>\nBTC · OKX: 1.5%\nBTC · OKX: 1.5%",
        "ETH · OKX: 1.5%\nETH · OKX: 1.5%",
    ]


def test_a_line_that_does_not_fit_is_never_cut():
    with pytest.raises(ValueError, match="longer than a message"):
        to_html("**" + "word " * 100 + "end**", 200)
