"""Finish a report: verification footer, file name, notices and messages of a limited size."""

from __future__ import annotations

from pathlib import Path

from .verify import VerificationResult


def add_footer(report: str, result: VerificationResult) -> str:
    """Append the line that says how many figures were traced to a tool."""
    return f"{report.rstrip()}\n\nVerified figures: {result.verified}/{result.total}\n"


def unverified_path(path: Path) -> Path:
    """``reports/2026-12-24.md`` becomes ``reports/2026-12-24.unverified.md``."""
    return path.with_name(f"{path.stem}.unverified{path.suffix}")


def save_report(report: str, path: Path, result: VerificationResult) -> Path:
    """Write the report and return its path, which is marked if any figure is unverified."""
    target = unverified_path(path) if result.unverified else path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report, encoding="utf-8")
    return target


def unverified_notice(path: Path, result: VerificationResult) -> str:
    """Sent instead of a report that failed verification. It never quotes the report."""
    failed = result.total - result.verified
    return (
        f"market-brief: {path.stem.removesuffix('.unverified')} failed verification\n\n"
        f"{failed} of {result.total} figures were not found in the data, so the report was not "
        f"sent. It is saved as {path.name} on the computer that made it."
    )


def no_report_notice(day: str, reason: str) -> str:
    """Sent when no report could be written."""
    return (
        f"market-brief: there is no report for {day}\n\nReason: {reason}.\n"
        "Run `market-brief doctor` on the computer that makes the reports."
    )


def title(text: str) -> str:
    """The first line, without the mark of a Markdown heading."""
    return text.strip().partition("\n")[0].lstrip("# ")


def split_message(text: str, limit: int) -> list[str]:
    """Split text into messages of at most ``limit`` characters, between lines when possible."""
    messages = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            messages.append(current)
            current = ""
        while len(line) > limit:
            messages.append(line[:limit])
            line = line[limit:]
        current += line
    messages.append(current)
    return [message.strip("\n") for message in messages if message.strip()]
