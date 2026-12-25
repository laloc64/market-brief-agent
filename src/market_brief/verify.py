"""Check that every figure in a report comes from the output of a tool."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of checking one report: ``verified + len(unverified) == total``."""

    verified: int
    total: int
    unverified: tuple[str, ...]


FIGURE_RE = re.compile(
    r"(?:[+\-−]?\$ ?|\$[+\-−]|[+\-−])?"  # sign and dollar: -$5, $5, $ 500, $-5, -2
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"  # digits, thousands separators, decimals
    r"(?: (?:thousand|million|billion|trillion)\b|[KMBT])?"  # abbreviations
    r"(?: ?%| percent\b)?"  # percentage
)


def _evidence(tool_results: Sequence[str]) -> set[Decimal]:
    """Set of Decimal values found in the tool results."""
    found: set[Decimal] = set()
    for text in tool_results:
        _collect(json.loads(text), found)
    return found


def _collect(value: object, found: set[Decimal]) -> None:
    """Add every value that is a number as a whole to ``found``, looking inside dicts and lists."""
    if isinstance(value, dict):
        for item in value.values():
            _collect(item, found)
    elif isinstance(value, list):
        for item in value:
            _collect(item, found)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, str | int | float):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return
        if number.is_finite():
            found.add(number)


def _figures(report: str) -> list[str]:
    """Figures as written in the report, in order."""
    figures = []
    for match in FIGURE_RE.finditer(report):
        text = match.group()
        if "%" in text or "$" in text or "." in text or "percent" in text:
            figures.append(text)
    return figures


def _to_decimal(figure: str) -> Decimal | None:
    """Value of a figure as written in the report, or None if it is abbreviated."""
    cleaned = figure.replace("percent", "").replace("−", "-")
    if any(char.isalpha() for char in cleaned):
        return None
    for symbol in ("$", "%", ",", " "):
        cleaned = cleaned.replace(symbol, "")
    return Decimal(cleaned)


def verify_figures(report: str, tool_results: Sequence[str]) -> VerificationResult:
    """Compare the figures written in ``report`` with the numbers the tools returned.

    ``report`` is the Markdown text without its "Verified figures" footer. ``tool_results`` holds
    the JSON text of every successful tool call, where numbers are strings such as ``"10.95"``,
    ``"-2.19"`` or ``"5120000000"``.

    What counts as a figure: a number with a percent sign (``12%``, ``12 %``) or the word
    ``percent``, with a dollar sign (``$64,000``, ``$ 500``, ``$-5,000``) or with decimals
    (``0.0001``). Other whole numbers, dates and times do not count. Every occurrence counts, so
    a figure repeated twice adds 2 to ``total``.

    How figures are compared: by exact decimal value, after removing ``$``, ``%`` and thousands
    separators. ``$64,000`` matches ``"64000.0"``, but ``10.9%`` does not match ``"10.95"``.
    The sign matters: ``+`` is optional, ``-`` and the Unicode minus (U+2212) are the same, and a
    Markdown bullet ("- 10.95%") is not a minus sign. Amounts abbreviated with K, M, B or T
    (``$5.12B``) or written with thousand, million, billion or trillion (``$10.95 billion``) are
    never verified, because the tools do not return them that way.

    What counts as evidence: only JSON values that are a number as a whole. Digits inside other
    text, such as a timestamp, prove nothing.

    ``unverified`` lists the figures without a match, in the order of the report and as written
    there, including their sign, ``$``, ``%`` and any K/M/B/T or word suffix.
    """
    evidence = _evidence(tool_results)
    figures = _figures(report)
    unverified = []
    for figure in figures:
        value = _to_decimal(figure)
        if value is None or value not in evidence:
            unverified.append(figure)
    return VerificationResult(
        verified=len(figures) - len(unverified),
        total=len(figures),
        unverified=tuple(unverified),
    )
