"""Check that every figure in a report comes from the output of a tool."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of checking one report: ``verified + len(unverified) == total``."""

    verified: int
    total: int
    unverified: tuple[str, ...]


def verify_figures(report: str, tool_results: Sequence[str]) -> VerificationResult:
    """Compare the figures written in ``report`` with the numbers the tools returned.

    ``report`` is the Markdown text without its "Verified figures" footer. ``tool_results`` holds
    the JSON text of every successful tool call, where numbers are strings such as ``"10.95"``,
    ``"-2.19"`` or ``"5120000000"``.

    What counts as a figure: a number with a percent sign (``12%``, ``12 %``), with a dollar sign
    (``$64,000``) or with decimals (``0.0001``). Other whole numbers, dates and times do not count.
    Every occurrence counts, so a figure repeated twice adds 2 to ``total``.

    How figures are compared: by exact decimal value, after removing ``$``, ``%`` and thousands
    separators. ``$64,000`` matches ``"64000.0"``, but ``10.9%`` does not match ``"10.95"``.
    The sign matters: ``+`` is optional, ``-`` and the Unicode minus (U+2212) are the same, and a
    Markdown bullet ("- 10.95%") is not a minus sign. Amounts abbreviated with K, M, B or T
    (``$5.12B``) are never verified, because the tools do not return them that way.

    What counts as evidence: only JSON values that are a number as a whole. Digits inside other
    text, such as a timestamp, prove nothing.

    ``unverified`` lists the figures without a match, in the order of the report and as written
    there, including their sign, ``$``, ``%`` and K/M/B/T suffix.
    """
    raise NotImplementedError("verify_figures is implemented by the project owner")
