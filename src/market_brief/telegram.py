"""Turn a finished report into Telegram's HTML, which has no headings, lists or tables.

The conversion only moves text around: figures are copied as written, never read as numbers.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from itertools import groupby

from .report import split_message
from .tools import BASES

EMPTY_CELL = "—"  # a dash that cannot be read as a minus sign

# Columns that say what a row is about, in the order they are written.
_KEYS = (
    {"asset", "base", "coin", "symbol"},
    {"exchange", "venue"},
    {"type", "kind"},
)
# The first value needs no label if it is the current one, because the heading already says it.
_CURRENT = re.compile(
    r"open interest|(current|latest)?( ?annualized)?( ?funding)?( ?(apr|rate))?", re.I
)
_NAMES = ("Binance", "Bybit", "Hyperliquid")  # the only labels that keep their capital letter


class Html(str):
    """A message in Telegram's HTML, to tell it from plain text."""


def to_html(report: str, limit: int) -> list[Html]:
    """Convert a Markdown report into messages of at most ``limit`` characters.

    Messages are split between blocks, or between lines if a block is too long. Every line opens
    and closes its own tags, so no message has half a tag or half a table row. Raises
    ``ValueError`` if that is not possible or if a table is malformed.
    """
    messages: list[str] = []
    for block in _blocks(report):
        if any(len(line) > limit for line in block.split("\n")):
            raise ValueError("a line is longer than a message")
        if messages and len(messages[-1]) + len("\n\n") + len(block) <= limit:
            messages[-1] += f"\n\n{block}"
        else:
            messages += split_message(block, limit)
    return [Html(message) for message in messages]


def _blocks(report: str) -> list[str]:
    """Paragraphs, lists and groups of table rows, each heading together with what follows it."""
    blocks: list[str] = []
    for is_table, lines in groupby(report.splitlines(), lambda line: line.startswith("|")):
        if is_table:
            found = _table(list(lines))
        else:
            text = "\n".join(_line(line.rstrip()) for line in lines)
            text = re.sub(r"^(<b>.*</b>)\n\n(?!<b>.*</b>$)", r"\1\n", text, flags=re.M)
            found = [block for block in re.split(r"\n{2,}", text.strip("\n")) if block]
        if is_table and found and blocks and re.fullmatch(r"<b>.*</b>", blocks[-1]):
            blocks[-1] += f"\n{found.pop(0)}"
        blocks += found
    return blocks


def _line(line: str) -> str:
    if heading := re.fullmatch(r"#{1,6}\s+(.+)", line):
        return f"<b>{re.sub('</?b>', '', _inline(heading[1]))}</b>"
    return _inline(re.sub(r"^(\s*)[-*]\s+", r"\1• ", line))


def _inline(text: str) -> str:
    """Escape the text, and then add the tags for bold and italics."""
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\*)", r"<b>\1</b>", text)
    # Italics can contain a whole bold text, but never only its beginning or its end.
    inside = r"(?=\S)((?:<b>[^<]*</b>|[^<{0}])+)(?<=\S)"
    text = re.sub(rf"(?<![\w*])\*{inside.format('*')}\*(?![\w*])", r"<i>\1</i>", text)
    return re.sub(rf"(?<!\w)_{inside.format('_')}_(?!\w)", r"<i>\1</i>", text)


def _table(lines: Sequence[str]) -> list[str]:
    """One line for each row, in one block for each asset if the table compares exchanges."""
    rows = [_cells(line) for line in lines]
    if len(rows) < 2 or not all(re.fullmatch(":?-+:?", cell) for cell in rows[1]):
        raise ValueError("a table has no header")
    header, body = [re.sub(r"[*_]", "", label) for label in rows[0]], rows[2:]
    if any(len(row) != len(header) for row in rows):
        raise ValueError("a table row has missing or extra cells")
    body = [[_inline(cell) or EMPTY_CELL for cell in row] for row in body]

    if len(header) > 1 and set(header[1:]) <= set(BASES):  # one column for each asset
        columns = range(1, len(header))
        return ["\n".join(f"{header[n]} · {row[0]}: {row[n]}" for row in body) for n in columns]

    names = [label.lower() for label in header]
    keys = [n for kind in _KEYS for n, name in enumerate(names) if name in kind] or [0]
    values = [n for n in range(len(header)) if n not in keys]
    labels = _labels([header[n] for n in values])
    groups: dict[str, list[str]] = {}
    # Other tables, such as the opportunities, are rankings: their order means something.
    by_asset = _KEYS[0] & set(names) and _KEYS[1] & set(names)
    for row in body:
        line = " · ".join(row[n] for n in keys)
        if values:
            line += f": {_describe(labels, [row[n] for n in values])}"
        groups.setdefault(row[keys[0]] if by_asset else "", []).append(line)
    return ["\n".join(group) for group in groups.values()]


def _cells(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))
    return [cell.strip().replace("\\|", "|") for cell in cells]


def _labels(header: Sequence[str]) -> list[str]:
    """Shorter column names. The first one is empty if its values can go without a label."""
    labels = []
    window = ""
    for label in header:
        label = re.sub(r"\baverage\b", "avg", label, flags=re.I)
        label = re.sub(r"\bmin(imum)? to max(imum)?\b", "range", label, flags=re.I)
        # "24h avg, 24h range" becomes "24h avg, range".
        found = re.match(r"\d+[- ]?h(ours?)? ", label)
        if found and found[0] == window:
            label = label.removeprefix(window)
        window = found[0] if found else ""
        if label[1:2].islower() and label not in _NAMES:
            label = label[0].lower() + label[1:]
        labels.append(html.escape(label, quote=False))
    if header and _CURRENT.fullmatch(header[0]):
        labels[0] = ""
    return labels


def _describe(labels: Sequence[str], cells: Sequence[str]) -> str:
    """``-0.07% (24h avg 4.80%, range -0.07% to 9.21%)``"""
    parts = [f"{label} {cell}".strip() for label, cell in zip(labels, cells, strict=True)]
    if labels[0] or len(parts) == 1:
        return ", ".join(parts)
    return f"{parts[0]} ({', '.join(parts[1:])})"
